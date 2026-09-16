"""paths 与 app_config 的测试：目录解析契约 + 配置读写原子性。

这两个模块是"路径正确性"的守门人——它们的错误会在迁移/打包后表现为
"配置写到奇怪的地方"或"资源找不到"，而这类问题很难在功能测试里暴露，
因此必须直接对契约做断言。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_network_suite import app_config, paths


class TestResourcePaths(unittest.TestCase):
    def test_resource_dir_exists(self):
        self.assertTrue(paths.resource_dir().is_dir())

    def test_skeleton_exists(self):
        self.assertTrue(paths.skeleton_path().is_file(), "骨架文件必须随包分发")
        self.assertGreater(paths.skeleton_path().stat().st_size, 0)

    def test_templates_dir_has_models(self):
        models = sorted(p.name for p in paths.templates_dir().glob("*.xml"))
        self.assertIn("2960-24TT.xml", models)
        self.assertIn("3560-24PS.xml", models)
        self.assertIn("Server-PT.xml", models)

    def test_fixture_exists(self):
        self.assertTrue((paths.fixtures_dir() / "sample_topology.pkt").is_file())

    def test_all_resources_live_under_resource_dir(self):
        """三个资源入口都必须在 resource_dir 之下（打包 add-data 只映射了它）。"""
        root = paths.resource_dir()
        for p in (paths.skeleton_path(), paths.templates_dir(), paths.fixtures_dir()):
            self.assertTrue(str(p).startswith(str(root)), f"{p} 不在 {root} 之下")

    def test_package_dir_is_the_package(self):
        self.assertEqual(paths.package_dir().name, "ai_network_suite")
        self.assertTrue((paths.package_dir() / "__init__.py").is_file())

    def test_resource_dir_frozen_uses_meipass(self):
        """打包运行时资源基准是 `sys._MEIPASS`，不是包目录。

        变异测试曾把 frozen 分支改成"仍用包目录"而没有任何测试失败——
        这条把打包后的资源定位钉住（`--add-data` 只映射到 `_MEIPASS/resources`）。
        """
        fake = Path(tempfile.gettempdir()) / "ans_fake_meipass"
        with (
            mock.patch.object(paths, "is_frozen", return_value=True),
            mock.patch("sys._MEIPASS", str(fake), create=True),
        ):
            self.assertEqual(paths.resource_dir(), fake / "resources")
            self.assertEqual(paths.skeleton_path(), fake / "resources" / "skeleton_82.pkt")

    def test_resource_dir_frozen_without_meipass_falls_back_to_exe_dir(self):
        """`_MEIPASS` **缺失**（异常环境）时退回 exe 同目录，而不是崩在 AttributeError。

        注意：这里不能用"把 `_MEIPASS` 置为空串"来模拟——``getattr(sys, "_MEIPASS", 默认值)``
        在属性**存在但为空**时返回的是空串（``Path("")`` 即当前目录），只有属性**不存在**
        才走兜底。源码运行时该属性天然不存在，因此这里直接断言它缺席。
        """
        if hasattr(sys, "_MEIPASS"):
            self.skipTest("当前进程运行于 PyInstaller 产物内，_MEIPASS 天然存在")
        fake_exe = Path(tempfile.gettempdir()) / "ans_fake2" / "app.exe"
        with (
            mock.patch.object(paths, "is_frozen", return_value=True),
            mock.patch("sys.executable", str(fake_exe)),
        ):
            self.assertEqual(paths.resource_dir(), fake_exe.parent / "resources")

    def test_is_frozen_false_under_tests(self):
        self.assertFalse(paths.is_frozen())


class TestSourceRootAndUnpacket(unittest.TestCase):
    def test_source_root_found_in_checkout(self):
        root = paths.source_root()
        self.assertIsNotNone(root, "源码检出中应能通过 pyproject.toml 标记定位仓库根")
        self.assertTrue((root / "pyproject.toml").is_file())

    def test_source_root_is_repo_root(self):
        root = paths.source_root()
        self.assertTrue((root / "README.md").is_file())
        self.assertTrue((root / "src" / "ai_network_suite").is_dir())

    def test_unpacket_dir_resolves(self):
        vendor = paths.unpacket_dir()
        self.assertIsNotNone(vendor)
        self.assertTrue((vendor / "repacket.py").is_file())
        self.assertTrue((vendor / "Decipher" / "pt_crypto.py").is_file())

    def test_source_root_none_when_no_marker(self):
        """不在源码检出中（例如已安装到 site-packages）时应返回 None 而不是乱猜。"""
        with mock.patch.object(paths, "_SOURCE_MARKER", "definitely-not-a-real-file-name"):
            self.assertIsNone(paths.source_root())


class TestAppDirContract(unittest.TestCase):
    """config.json 的落盘位置契约（ADR-03）。"""

    def test_env_override_wins(self):
        with (
            tempfile.TemporaryDirectory(prefix="ans_test_paths_") as d,
            mock.patch.dict(os.environ, {paths.CONFIG_DIR_ENV: d}),
        ):
            self.assertEqual(paths.app_dir(), Path(d).resolve())
            self.assertEqual(paths.app_config_file(), Path(d).resolve() / "config.json")

    def test_env_override_expands_user(self):
        with mock.patch.dict(os.environ, {paths.CONFIG_DIR_ENV: "~"}):
            self.assertEqual(paths.app_dir(), Path.home().resolve())

    def test_source_run_uses_repo_root(self):
        """源码运行时 config.json 落在仓库根——**绝不落在包目录内**。"""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(paths.CONFIG_DIR_ENV, None)
            self.assertEqual(paths.app_dir(), paths.source_root())

    def test_never_inside_package_dir(self):
        """这是 ADR-03 的核心：包化迁移后不能把含 API Key 的配置写进源码包目录。"""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(paths.CONFIG_DIR_ENV, None)
            app_dir = paths.app_dir().resolve()
            pkg_dir = paths.package_dir().resolve()
            self.assertNotEqual(app_dir, pkg_dir)
            self.assertNotIn(pkg_dir, app_dir.parents)
            self.assertNotEqual(app_config.config_path().parent.resolve(), pkg_dir)

    def test_frozen_uses_executable_dir(self):
        fake_exe = Path(tempfile.gettempdir()) / "ans_fake" / "app.exe"
        with (
            mock.patch.object(paths, "is_frozen", return_value=True),
            mock.patch("sys.executable", str(fake_exe)),
        ):
            self.assertEqual(paths.app_dir(), fake_exe.parent)

    def test_blank_override_is_treated_as_unset(self):
        """空白值不能被当成路径。

        旧行为：``Path("   ")`` 在 Win32 上会被去掉尾空格 → 解析成**当前工作目录**，
        于是 config.json（含 API Key）会出现在一个用户完全没指定的目录里
        （对抗式复核 B-7）。
        """
        for blank in ("", "   ", "\t"):
            with (
                self.subTest(blank=repr(blank)),
                mock.patch.dict(os.environ, {paths.CONFIG_DIR_ENV: blank}),
            ):
                self.assertEqual(paths.app_dir(), paths.source_root())

    def test_relative_override_resolves_against_cwd_and_warns(self):
        """相对路径可用，但必须解析成绝对路径并留下 warning（否则"Key 写到哪了"不可见）。"""
        with (
            mock.patch.dict(os.environ, {paths.CONFIG_DIR_ENV: "ans-rel-config"}),
            self.assertLogs("ai_network_suite.paths", level="WARNING") as logs,
        ):
            resolved = paths.app_dir()
        self.assertTrue(resolved.is_absolute())
        self.assertEqual(resolved, (Path.cwd() / "ans-rel-config").resolve())
        self.assertIn(paths.CONFIG_DIR_ENV, "\n".join(logs.output))

    def test_absolute_override_does_not_warn(self):
        with (
            tempfile.TemporaryDirectory(prefix="ans_test_paths_") as d,
            mock.patch.dict(os.environ, {paths.CONFIG_DIR_ENV: d}),
            mock.patch.object(paths._log, "warning") as warn,
        ):
            self.assertEqual(paths.app_dir(), Path(d).resolve())
        warn.assert_not_called()

    def test_override_pointing_at_a_file_falls_back_with_warning(self):
        """把覆盖值指向**文件**时必须告警并回退，而不是让后续写入神秘失败。

        第二轮复核 A14：`NUL` 这类名字会被解析成一个"文件"路径，
        保存配置时抛 `OSError [Errno 9] Bad file descriptor`，用户完全看不懂。
        """
        with tempfile.TemporaryDirectory(prefix="ans_test_paths_") as d:
            a_file = Path(d) / "not_a_dir.json"
            a_file.write_text("{}", encoding="utf-8")
            with (
                mock.patch.dict(os.environ, {paths.CONFIG_DIR_ENV: str(a_file)}),
                mock.patch.object(paths._log, "warning") as warn,
            ):
                resolved = paths.app_dir()
        self.assertNotEqual(resolved, a_file.resolve())
        self.assertEqual(resolved, paths.source_root())
        warn.assert_called_once()


class TestDefaultConfig(unittest.TestCase):
    def test_defaults_without_env(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            cfg = app_config.default_config()
        self.assertEqual(cfg["provider"], "deepseek")
        self.assertEqual(cfg["api_base"], "https://api.deepseek.com/v1")
        self.assertEqual(cfg["api_key"], "")
        self.assertEqual(cfg["model"], "deepseek-chat")

    def test_env_overrides(self):
        env = {
            "DEEPSEEK_API_BASE": "http://x/v1",
            "DEEPSEEK_API_KEY": "sk-env",
            "DEEPSEEK_MODEL": "m-env",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            cfg = app_config.default_config()
        self.assertEqual(cfg["api_base"], "http://x/v1")
        self.assertEqual(cfg["api_key"], "sk-env")
        self.assertEqual(cfg["model"], "m-env")


class TestConfigRoundTrip(unittest.TestCase):
    def test_save_then_load(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            p = Path(d) / "config.json"
            app_config.save_app_config({"api_key": "sk-abc", "model": "m1"}, p)
            loaded = app_config.load_app_config(p)
            self.assertEqual(loaded["api_key"], "sk-abc")
            self.assertEqual(loaded["model"], "m1")
            # 未写入的字段回退默认值
            self.assertEqual(loaded["provider"], "deepseek")

    def test_missing_file_returns_defaults(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            cfg = app_config.load_app_config(Path(d) / "nope.json")
            self.assertEqual(cfg["api_key"], "")

    def test_corrupt_json_returns_defaults_and_logs(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            p = Path(d) / "config.json"
            p.write_text("{ this is not json", encoding="utf-8")
            with self.assertLogs("ai_network_suite.app_config", level="WARNING") as cm:
                cfg = app_config.load_app_config(p)
            self.assertEqual(cfg["api_key"], "")
            self.assertTrue(any("无法读取" in m for m in cm.output))

    def test_non_dict_json_returns_defaults(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
            cfg = app_config.load_app_config(p)
            self.assertEqual(cfg["provider"], "deepseek")

    def test_non_string_values_ignored(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            p = Path(d) / "config.json"
            p.write_text(json.dumps({"api_key": 12345, "model": "ok"}), encoding="utf-8")
            cfg = app_config.load_app_config(p)
            self.assertEqual(cfg["api_key"], "")
            self.assertEqual(cfg["model"], "ok")

    def test_save_creates_parent_dirs(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            p = Path(d) / "nested" / "deeper" / "config.json"
            app_config.save_app_config({"api_key": "k"}, p)
            self.assertTrue(p.is_file())

    def test_save_is_atomic_and_leaves_no_temp_files(self):
        """原子写入：失败/成功都不应残留 .tmp 文件。"""
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            p = Path(d) / "config.json"
            app_config.save_app_config({"api_key": "sk-1"}, p)
            app_config.save_app_config({"api_key": "sk-2"}, p)
            leftovers = [f.name for f in Path(d).iterdir() if f.name != "config.json"]
            self.assertEqual(leftovers, [], f"原子写入残留了临时文件: {leftovers}")
            self.assertEqual(app_config.load_app_config(p)["api_key"], "sk-2")

    def test_save_returns_path_string(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            p = Path(d) / "config.json"
            self.assertEqual(app_config.save_app_config({}, p), str(p))

    def test_save_failure_cleans_temp_file(self):
        """写入过程失败时不得留下半截临时文件，且异常应向上抛。"""
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            p = Path(d) / "config.json"
            with (
                mock.patch("json.dump", side_effect=OSError("disk full")),
                self.assertRaises(OSError),
            ):
                app_config.save_app_config({"api_key": "x"}, p)
            leftovers = list(Path(d).iterdir())
            self.assertEqual(leftovers, [], f"失败后残留: {[f.name for f in leftovers]}")

    def test_config_path_uses_app_dir(self):
        with (
            tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d,
            mock.patch.dict(os.environ, {paths.CONFIG_DIR_ENV: d}),
        ):
            self.assertEqual(app_config.config_path().parent, Path(d).resolve())
            self.assertEqual(app_config.get_app_dir(), Path(d).resolve())


class TestConstants(unittest.TestCase):
    def test_config_filename(self):
        self.assertEqual(app_config.CONFIG_FILENAME, "config.json")

    def test_config_path_name(self):
        self.assertEqual(app_config.config_path().name, "config.json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
