"""logging_setup 的测试：密钥脱敏与日志落地。

脱敏是本项目的安全声明之一（README / SECURITY.md 都写着"日志出口已脱敏"），
因此必须有测试把它钉住——否则它只是代码里的一句话。
"""

from __future__ import annotations

import logging
import os
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from ai_network_suite import logging_setup, paths


def _reset_logging() -> None:
    """关闭并移除根日志处理器，使测试之间互不影响。

    **必须**在 `TemporaryDirectory` 退出前调用：Windows 不允许删除仍被
    `FileHandler` 打开的文件，否则临时目录清理会抛 NotADirectoryError。
    """
    logging.shutdown()
    logging_setup._configured = False
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()


def _read_and_close(path: Path) -> str:
    """先关闭日志句柄再读文件，避免 Windows 上的占用问题。"""
    content = path.read_text(encoding="utf-8")
    _reset_logging()
    return content


class TestRedact(unittest.TestCase):
    """各种密钥形态都必须被抹掉。

    用例集合直接来自对抗式复核（缺陷 B-5）实测**泄漏**的那几类：
    原实现只认小写 ``sk-`` 且要求 ≥6 字符、键名与 ``=`` 之间不允许引号/方括号，
    于是 ``SK-…``、``sk-abc``、``Bearer xyz``、``xoxb-``/``ghp_``/``AIza``、
    ``os.environ["api_key"] = …`` 全部原样落进日志。
    """

    #: (原始文本, 其中绝不允许出现在输出里的"秘密")
    LEAKY_CASES: ClassVar[list[tuple[str, str]]] = [
        ("key=sk-abcdef123456", "sk-abcdef123456"),
        ("SK-ABCDEF123456", "SK-ABCDEF123456"),
        ("sk-abc", "sk-abc"),
        ("Authorization: Bearer xyz", "xyz"),
        ("Authorization: Bearer abcdef1234567890", "abcdef1234567890"),
        ("xoxb-1234567890-abcdef", "xoxb-1234567890-abcdef"),
        ("ghp_ABCDEFGHIJKLMNOPQRST", "ghp_ABCDEFGHIJKLMNOPQRST"),
        ("AIzaSyA1234567890abcdef", "AIzaSyA1234567890abcdef"),
        ("AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
        ("glpat-abcdefghijklmn", "glpat-abcdefghijklmn"),
        ('os.environ["api_key"] = "abcdef123456"', "abcdef123456"),
        ('{"api_key": "supersecret12345"}', "supersecret12345"),
        ("api_key=supersecret12345", "supersecret12345"),
        ("apikey: supersecret12345", "supersecret12345"),
        ("API_KEY = supersecret12345", "supersecret12345"),
        ("access_token=supersecret12345", "supersecret12345"),
        # 第二轮复核 A15 补的缺口
        ('{"key": "9f3a2b7c8d1e4f5a6b0c9d8e7f6a5b4c"}', "9f3a2b7c8d1e4f5a6b0c9d8e7f6a5b4c"),
        ("Authorization: Basic YWJjZGVmZ2hpamtsbW5vcA==", "YWJjZGVmZ2hpamtsbW5vcA=="),
        ("AccountKey=YWJjZGVmZ2hpamtsbW5vcA==", "YWJjZGVmZ2hpamtsbW5vcA=="),
        ("password: hunter2secret", "hunter2secret"),
        ("client_secret=abcdefghijklmnop", "abcdefghijklmnop"),
        ("token\x00=abcdef", "abcdef"),
        ("hf_ABCDEFGHIJKLMNOP", "hf_ABCDEFGHIJKLMNOP"),
        ("npm_abcdefghijklmnop", "npm_abcdefghijklmnop"),
        ("pypi-AgEIcHlwaS5vcmcCJGFiY2Rl", "pypi-AgEIcHlwaS5vcmcCJGFiY2Rl"),
    ]

    def test_secret_shapes_are_all_masked(self):
        for text, secret in self.LEAKY_CASES:
            with self.subTest(text=text):
                out = logging_setup.redact(text)
                self.assertNotIn(secret, out, f"密钥未被抹掉: {text!r} -> {out!r}")
                self.assertIn("***", out)

    def test_masking_does_not_eat_surrounding_structure(self):
        """掩码不能把结尾的引号/括号一起吃掉（A15：会破坏结构化日志）。"""
        self.assertEqual(
            logging_setup.redact("{'Authorization': 'Bearer abcdef123456'}"),
            "{'Authorization': 'Bearer ***'}",
        )
        self.assertEqual(
            logging_setup.redact('headers={"Authorization": "Bearer abcdef123456"}'),
            'headers={"Authorization": "Bearer ***"}',
        )

    def test_plain_text_unchanged(self):
        # 掩码不能变成"见谁掩谁"：无害文本必须原样保留
        for text in ("普通日志内容", "max_tokens=500", "the monkey ate a banana"):
            with self.subTest(text=text):
                self.assertEqual(logging_setup.redact(text), text)

    def test_short_assignment_values_are_masked(self):
        """赋值形态的长度阈值必须真的生效（第三轮复核 L2）。

        变异实测：阈值从 ``{2,}`` 抬到 ``{6,}`` 时全套测试仍然全绿——现有用例里的
        Key 都很长。这里补 2–5 字符的短值，把"阈值降到 2"这个设计意图钉住
        （短 Key 在测试夹具与本地部署里很常见）。
        """
        for value in ("ab", "abc", "abcd", "abcde"):
            with self.subTest(value=value):
                out = logging_setup.redact(f"api_key={value}")
                self.assertNotIn(value, out, f"短值 {value!r} 未被掩码")
                self.assertIn("***", out)

    def test_two_to_five_char_values_only_masked_in_assignment_form(self):
        """短值掩码不能扩散成"见谁掩谁"：普通短词必须原样保留。"""
        for text in ("key 是 ab", "the cat sat", "a b c"):
            with self.subTest(text=text):
                self.assertEqual(logging_setup.redact(text), text)

    def test_empty_and_none_like(self):
        self.assertEqual(logging_setup.redact(""), "")


class TestRedactingFormatter(unittest.TestCase):
    """真实日志链路上也必须脱敏（不能只在直接调用 redact 时才生效）。"""

    def setUp(self):
        _reset_logging()

    def tearDown(self):
        _reset_logging()

    def test_log_record_is_redacted_end_to_end(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_log_") as d:
            path = Path(d) / "app.log"
            returned = logging_setup.setup_logging(level="INFO", log_file=path)
            self.assertEqual(returned, path)
            logger = logging.getLogger("ans.test.redact")
            logger.warning("调用接口失败，api_key=%s", "supersecret12345")
            content = _read_and_close(path)
            self.assertNotIn("supersecret12345", content, "日志文件中出现了完整密钥")
            self.assertIn("***", content)

    def test_log_record_with_bearer_redacted(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_log_") as d:
            path = Path(d) / "app.log"
            logging_setup.setup_logging(log_file=path)
            logging.getLogger("ans.test.bearer").error("headers=Bearer abcdef1234567890")
            content = _read_and_close(path)
            self.assertNotIn("abcdef1234567890", content)


class TestSetupLogging(unittest.TestCase):
    def setUp(self):
        _reset_logging()

    def tearDown(self):
        _reset_logging()
        os.environ.pop(logging_setup.LOG_LEVEL_ENV, None)
        os.environ.pop(logging_setup.LOG_FILE_ENV, None)

    def test_returns_none_when_only_stderr(self):
        """未指定文件且非打包运行时不落文件，只输出到 stderr。"""
        self.assertFalse(paths.is_frozen(), "该断言前提：测试运行于源码模式")
        self.assertIsNone(logging_setup.setup_logging(level="INFO", log_file=None))

    def test_explicit_file_target_created(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_log_") as d:
            path = Path(d) / "x.log"
            logging_setup.setup_logging(log_file=path)
            logging.getLogger("ans.test.file").info("hello")
            self.assertIn("hello", _read_and_close(path))

    def test_env_level_is_respected(self):
        with mock.patch.dict(os.environ, {logging_setup.LOG_LEVEL_ENV: "DEBUG"}):
            logging_setup.setup_logging()
            self.assertEqual(logging.getLogger().level, logging.DEBUG)

    def test_env_file_is_respected(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_log_") as d:
            path = Path(d) / "from_env.log"
            with mock.patch.dict(os.environ, {logging_setup.LOG_FILE_ENV: str(path)}):
                returned = logging_setup.setup_logging()
            self.assertEqual(returned, path)
            _reset_logging()

    def test_explicit_argument_overrides_env(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_log_") as d:
            explicit = Path(d) / "explicit.log"
            env_path = Path(d) / "env.log"
            with mock.patch.dict(os.environ, {logging_setup.LOG_FILE_ENV: str(env_path)}):
                returned = logging_setup.setup_logging(log_file=explicit)
            self.assertEqual(returned, explicit)
            _reset_logging()

    def test_idempotent(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_log_") as d:
            path = Path(d) / "once.log"
            first = logging_setup.setup_logging(log_file=path)
            handlers_after_first = len(logging.getLogger().handlers)
            second = logging_setup.setup_logging(log_file=path)
            self.assertEqual(first, second, "同一路径重复调用不应改变目标文件")
            self.assertEqual(
                len(logging.getLogger().handlers),
                handlers_after_first,
                "重复调用不应重复添加处理器",
            )
            # 换成**不同**路径必须显式报错，而不是静默忽略（第三轮复核 A9）：
            # 原实现直接返回第一次的路径、既不切换也不告警，调用方以为
            # 自己指定的文件在写，实际那个文件根本没被创建。
            with self.assertRaises(ValueError) as ctx:
                logging_setup.setup_logging(log_file=Path(d) / "twice.log")
            self.assertIn("twice.log", str(ctx.exception))
            self.assertEqual(
                len(logging.getLogger().handlers),
                handlers_after_first,
                "报错路径不得顺手再挂一个处理器",
            )
            _reset_logging()

    def test_unwritable_target_falls_back_to_stderr(self):
        """不可写的日志路径不应让程序崩溃，而应退回 stderr。"""
        unwritable = (
            Path("Z:/definitely/not/a/dir/x.log") if os.name == "nt" else Path("/proc/x/y.log")
        )
        returned = logging_setup.setup_logging(log_file=unwritable)
        self.assertIsNone(returned)
        self.assertTrue(logging.getLogger().handlers, "退回 stderr 后仍应有处理器")

    def test_frozen_unwritable_app_dir_falls_back_to_temp(self):
        """冻结运行 + exe 目录不可写时，必须退到**临时目录**而不是丢弃日志。

        第二轮复核 A11：windowed 冻结进程的 stderr 为 ``None``，回退到 stderr
        等于日志彻底消失（Program Files 这类只读目录下完全无法诊断）。
        """
        unwritable = Path("Z:/definitely/not/a/dir") if os.name == "nt" else Path("/proc/nope")
        with (
            mock.patch.object(paths, "is_frozen", return_value=True),
            mock.patch.object(
                logging_setup, "_default_log_file", return_value=unwritable / "a.log"
            ),
        ):
            returned = logging_setup.setup_logging()
        try:
            self.assertIsNotNone(returned, "必须退到临时目录，而不是丢弃日志")
            assert returned is not None
            self.assertEqual(returned.parent, Path(tempfile.gettempdir()))
            self.assertTrue(
                any(isinstance(h, logging.FileHandler) for h in logging.getLogger().handlers),
                "退到临时目录后仍应是文件处理器（stderr 在 windowed 下不可用）",
            )
        finally:
            _reset_logging()

    def test_third_party_loggers_quieted(self):
        logging_setup.setup_logging()
        for name in ("urllib3", "requests"):
            self.assertGreaterEqual(
                logging.getLogger(name).level,
                logging.WARNING,
                f"{name} 在 DEBUG 下会打印含 Authorization 的请求头",
            )

    def test_default_log_file_under_app_dir(self):
        self.assertEqual(logging_setup._default_log_file().parent, paths.app_dir())

    def test_get_logger_returns_logger(self):
        logger = logging_setup.get_logger("ans.test.get")
        self.assertIsInstance(logger, logging.Logger)
        self.assertEqual(logger.name, "ans.test.get")


class TestBareKeyNotRedacted(unittest.TestCase):
    """已知边界：没有前缀的裸密钥不会被识别（无法与普通字符串区分）。

    这个测试把该限制**显式固定下来**，避免有人误以为脱敏是"万能"的。
    实践中的防线是：代码里从不直接记录 cfg["api_key"]（见 nlp_parser 的用法）。
    """

    def test_bare_high_entropy_string_unchanged(self):
        raw = "abcdef1234567890abcdef"
        self.assertEqual(logging_setup.redact(raw), raw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
