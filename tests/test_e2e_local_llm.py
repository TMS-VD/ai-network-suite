"""端到端：**真实 HTTP** 往返（本地服务器）→ 真 `pkt` 产物。

为什么单独一个文件
------------------
前三轮复核都指出同一个空白："所有 LLM 相关测试都把 `requests.post` 打在函数层，
**从未真正走过一次 HTTP**"。于是这些行为只在假 transport 下被验证过：

* 真实的请求头/URL 拼装（`api_base` + `/chat/completions`）；
* 真实 socket 上的重试（429/5xx/超时 vs 401/400）；
* 真实响应体解析、截断检测；
* 从自然语言一路到 **可解密回读的 `.pkt`** 的完整管线。

本文件在 `127.0.0.1` 上起一个脚本化的 OpenAI 兼容服务，用**真实网络栈**跑完整流程；
不依赖外网、不需要 API Key 配额，失败时能给出确定的复现。
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ai_network_suite import pipeline, topology_builder

#: 一份合法的最小拓扑规格（用于伪造"模型返回"）
SPEC = {
    "devices": [
        {"name": "SW1", "type": "switch", "model": "2960-24TT", "config": ["hostname SW1"]},
        {"name": "PC1", "type": "pc"},
        {"name": "PC2", "type": "pc"},
    ],
    "links": [
        {"src": "SW1", "src_port": "FastEthernet0/1", "dst": "PC1", "dst_port": "FastEthernet0"},
        {"src": "SW1", "src_port": "FastEthernet0/2", "dst": "PC2", "dst_port": "FastEthernet0"},
    ],
}


def _completion(content: str, finish_reason: str = "stop") -> bytes:
    return json.dumps(
        {
            "choices": [
                {
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": finish_reason,
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
    ).encode("utf-8")


class _ScriptedServer:
    """脚本化的 OpenAI 兼容服务：按序返回 (状态码, 响应体)。"""

    def __init__(self, script: list[tuple[int, bytes]]):
        self.script = list(script)
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.requests.append(
                    {
                        "path": self.path,
                        "authorization": self.headers.get("Authorization", ""),
                        "body": body.decode("utf-8", errors="replace"),
                    }
                )
                status, payload = (
                    outer.script.pop(0) if outer.script else (500, b'{"error":"no script left"}')
                )
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):  # 静音：避免污染测试输出
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def api_base(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


class TestEndToEndOverRealHttp(unittest.TestCase):
    def setUp(self):
        self._servers: list[_ScriptedServer] = []
        self._tmp = tempfile.TemporaryDirectory(prefix="ans_e2e_")
        self.addCleanup(self._tmp.cleanup)

    def tearDown(self):
        for server in self._servers:
            server.close()

    def _serve(self, script: list[tuple[int, bytes]]) -> _ScriptedServer:
        server = _ScriptedServer(script)
        self._servers.append(server)
        return server

    def _config(self, server: _ScriptedServer) -> dict[str, str]:
        return {"api_base": server.api_base, "api_key": "sk-e2e-test-key", "model": "deepseek-chat"}

    def test_full_pipeline_writes_decryptable_pkt(self):
        """自然语言 →（真实 HTTP）→ .pkt，且产物能解密回读。"""
        server = self._serve([(200, _completion(json.dumps(SPEC, ensure_ascii=False)))])
        out = Path(self._tmp.name) / "e2e.pkt"

        result = pipeline.generate_topology(
            "两台 PC 连到交换机", str(out), config=self._config(server)
        )

        # 1) 真的发出了一次 HTTP 请求，URL 与头都符合 OpenAI 兼容约定
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(server.requests[0]["path"], "/v1/chat/completions")
        self.assertEqual(server.requests[0]["authorization"], "Bearer sk-e2e-test-key")
        # 请求体是 JSON，中文被转义（\uXXXX），所以按结构断言而不是按原始字符串
        sent = json.loads(server.requests[0]["body"])
        self.assertEqual(sent["model"], "deepseek-chat")
        user_messages = [m for m in sent["messages"] if m["role"] == "user"]
        self.assertEqual([m["content"] for m in user_messages], ["两台 PC 连到交换机"])
        self.assertTrue(
            any(m["role"] == "system" for m in sent["messages"]),
            "系统提示词应随请求一起发出",
        )
        # 2) 产物落盘且能解密回读
        self.assertTrue(out.is_file(), "应产出 .pkt 文件")
        verified = topology_builder.verify_pkt(str(out))
        self.assertEqual(sorted(d["name"] for d in verified["devices"]), ["PC1", "PC2", "SW1"])
        self.assertEqual(len(verified["links"]), 2)
        # 3) 管线返回值与产物一致
        self.assertEqual(result.out_path, str(out))
        self.assertEqual(len(result.spec["links"]), 2)

    def test_retry_happens_on_a_real_socket(self):
        """429 → 200：真实 socket 上的重试必须生效（且只重试可重试错误）。"""
        server = self._serve(
            [
                (429, b'{"error":"rate limited"}'),
                (200, _completion(json.dumps(SPEC, ensure_ascii=False))),
            ]
        )
        out = Path(self._tmp.name) / "retry.pkt"
        pipeline.generate_topology("两台 PC 连到交换机", str(out), config=self._config(server))
        self.assertEqual(len(server.requests), 2, "首次 429 后应重试一次并成功")
        self.assertTrue(out.is_file())

    def test_401_is_not_retried_and_does_not_leak_the_key(self):
        """401 属不可重试错误：只请求一次，且错误文本里不得出现 Key。"""
        server = self._serve([(401, b'{"error":"invalid api key"}')])
        out = Path(self._tmp.name) / "nope.pkt"
        with self.assertRaises(RuntimeError) as ctx:
            pipeline.generate_topology("两台 PC 连到交换机", str(out), config=self._config(server))
        self.assertEqual(len(server.requests), 1, "401 不应被重试")
        self.assertNotIn("sk-e2e-test-key", str(ctx.exception), "错误文本泄漏了 API Key")
        self.assertFalse(out.exists(), "失败时不应留下半成品产物")

    def test_truncated_response_is_reported(self):
        """finish_reason=length 时给出"被截断"的明确错误，而不是盲重试。"""
        server = self._serve(
            [(200, _completion('{"devices": [{"name": "SW1"', finish_reason="length"))]
        )
        out = Path(self._tmp.name) / "trunc.pkt"
        with self.assertRaises(RuntimeError) as ctx:
            pipeline.generate_topology("两台 PC 连到交换机", str(out), config=self._config(server))
        self.assertIn("截断", str(ctx.exception))
        self.assertEqual(len(server.requests), 1, "截断不应触发重试")

    def test_malformed_spec_from_server_fails_loudly(self):
        """服务端返回结构合法但内容畸形的 JSON 时，报错必须**可定位**。

        真实行为分两级（两者都带定位信息）：模型输出不可用时是 `RuntimeError`
        （`devices[i].type=…`），通过后进入规格契约校验时是 `ValueError`。
        这里断言前者，并顺带确认错误文本里没有 API Key。
        """
        bad = {"devices": [{"name": "SW1"}], "links": []}  # 缺 type
        server = self._serve([(200, _completion(json.dumps(bad, ensure_ascii=False)))])
        out = Path(self._tmp.name) / "bad.pkt"
        with self.assertRaises(RuntimeError) as ctx:
            pipeline.generate_topology("两台 PC 连到交换机", str(out), config=self._config(server))
        message = str(ctx.exception)
        self.assertIn("devices[0]", message, f"错误信息缺少定位信息：{message}")
        self.assertIn("type", message)
        self.assertNotIn("sk-e2e-test-key", message, "错误文本泄漏了 API Key")
        self.assertFalse(out.exists(), "失败时不应留下半成品产物")

    def test_duplicate_device_names_are_located(self):
        """设备名重复时明确指出重复的名字，而不是泛泛的"名称非法"。"""
        bad = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW1", "type": "switch"},
            ],
            "links": [],
        }
        server = self._serve([(200, _completion(json.dumps(bad, ensure_ascii=False)))])
        out = Path(self._tmp.name) / "dup.pkt"
        with self.assertRaises(RuntimeError) as ctx:
            pipeline.generate_topology("一台交换机", str(out), config=self._config(server))
        message = str(ctx.exception)
        self.assertIn("设备名重复：SW1", message)
        self.assertFalse(out.exists())

    def test_blank_device_name_is_located(self):
        bad = {"devices": [{"name": "  ", "type": "switch"}], "links": []}
        server = self._serve([(200, _completion(json.dumps(bad, ensure_ascii=False)))])
        out = Path(self._tmp.name) / "blank.pkt"
        with self.assertRaises(RuntimeError) as ctx:
            pipeline.generate_topology("一台交换机", str(out), config=self._config(server))
        self.assertIn("devices[0]", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
