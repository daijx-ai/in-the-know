"""每天的 AI 扫描开关（scripts/ai_scan.py）和公开版默认配置。全部在临时目录里，不碰 launchctl。"""
import json, os, plistlib, stat, unittest
from pathlib import Path
from helpers import Env
import ai_scan, xlys


class AiScanTests(Env):
    def setUp(self):
        super().setUp()
        self.agents = self.tmp / "LaunchAgents"
        os.environ["XLYS_LAUNCH_AGENTS_DIR"] = str(self.agents)
        os.environ["XLYS_NO_LAUNCHCTL"] = "1"
        self.claude = self.tmp / "claude"
        self.claude_log = self.tmp / "claude-args.json"
        self.claude.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"" + str(self.claude_log) + "\"\necho 扫描完了\n")
        self.claude.chmod(self.claude.stat().st_mode | stat.S_IEXEC)

    def tearDown(self):
        for k in ("XLYS_LAUNCH_AGENTS_DIR", "XLYS_NO_LAUNCHCTL"):
            os.environ.pop(k, None)
        super().tearDown()

    def cfg_file(self):
        return json.loads((self.data / "config.json").read_text())

    def test_enable_refuses_without_claude(self):
        self.write_config(claude_bin=None)
        orig = xlys.find_tool
        xlys.find_tool = lambda *a, **k: None
        try:
            with self.assertRaises(SystemExit):
                ai_scan.enable("07:30")
        finally:
            xlys.find_tool = orig
        self.assertFalse(ai_scan.plist_path().exists())
        self.assertIsNone(self.cfg_file().get("automation_id"))

    def test_enable_disable_roundtrip(self):
        self.write_config(claude_bin=str(self.claude))
        ai_scan.enable("08:05")
        with open(ai_scan.plist_path(), "rb") as f:
            pl = plistlib.load(f)
        self.assertEqual(pl["Label"], ai_scan.LABEL)
        self.assertEqual(pl["StartCalendarInterval"], [{"Hour": 8, "Minute": 5}])
        self.assertEqual(pl["ProgramArguments"][-1], "run")
        self.assertEqual(pl["EnvironmentVariables"]["XLYS_DATA_DIR"], str(self.data))
        self.assertEqual(self.cfg_file()["automation_id"], "launchd")
        self.assertTrue(ai_scan.disable())
        self.assertFalse(ai_scan.plist_path().exists())
        self.assertIsNone(self.cfg_file()["automation_id"])

    def test_bad_time_rejected(self):
        self.write_config(claude_bin=str(self.claude))
        for at in ("25:00", "07:30,", "早上"):
            with self.assertRaises(SystemExit):
                ai_scan.enable(at)
        self.assertFalse(ai_scan.plist_path().exists())

    def test_twice_a_day(self):
        self.write_config(claude_bin=str(self.claude))
        self.assertIn("07:30、18:30", ai_scan.enable("18:30，07:30"))
        with open(ai_scan.plist_path(), "rb") as f:
            self.assertEqual(plistlib.load(f)["StartCalendarInterval"], [{"Hour": 7, "Minute": 30}, {"Hour": 18, "Minute": 30}])
        self.assertIn("每天：07:30、18:30", ai_scan.status())

    def test_only_named_readonly_wechat_tools_pass(self):
        good = ["mcp__wechat__list_chats", "mcp__wx__getMessages", "Bash(wxread history *)"]
        bad = ["mcp__wechat__send_message", "mcp__wx__sendText", "mcp__wechat__mark_read", "mcp__wechat__*", "mcp__wechat",
               "Bash(*)", "Bash(wxread *)", "Bash(wxread send *)", "Bash(python3 x *)", "Bash(wxread list; rm *)", "Bash", ""]
        self.assertEqual([n for n in good + bad if ai_scan.readonly_tool(n)], good)
        self.write_config(claude_bin=str(self.claude), wechat={"tools": good + bad[:1]})
        self.assertEqual(ai_scan.run(), 0)
        args = self.claude_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(args[args.index("--allowedTools") + 1:], [*ai_scan.TOOLS, *good])
        self.assertIn("没放行（名字不像只读，或写法太宽）：mcp__wechat__send_message", ai_scan.status())
        self.write_config(claude_bin=str(self.claude), wechat={"tools": good}, sources={"wechat": False})
        self.assertEqual(ai_scan.run(), 0)
        self.assertNotIn(good[0], self.claude_log.read_text(encoding="utf-8"), "微信没打开就不带它的工具")

    def test_run_uses_own_prompt_and_clears_lock(self):
        self.write_config(claude_bin=str(self.claude))
        own = self.data / "prompts" / "extract.md"
        own.parent.mkdir(exist_ok=True)
        own.write_text("我的扫描", encoding="utf-8")
        self.assertEqual(ai_scan.run(), 0)
        args = self.claude_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(args[0], "-p")
        self.assertIn(str(own), args[1])
        self.assertIn("--add-dir", args)
        self.assertEqual(args[args.index("--add-dir") + 1], str(self.data))
        self.assertIn("Bash(python3 scripts/*)", args)
        self.assertFalse(ai_scan.lock_path().exists())

    def test_run_skips_when_locked(self):
        self.write_config(claude_bin=str(self.claude))
        ai_scan.lock_path().write_text("x")
        self.assertEqual(ai_scan.run(), 0)
        self.assertFalse(self.claude_log.exists())


class PublicDefaultsTests(Env):
    def test_fresh_config_only_chaoxi(self):
        (self.data / "config.json").unlink()
        cfg = xlys.load_config()
        self.assertEqual([k for k, v in cfg["sources"].items() if v], ["chaoxi"])
        self.assertEqual(cfg["school_dirs"], [])
        self.assertIsNone(cfg["whereabouts"])
        self.assertIsNone(cfg["automation_id"])
        self.assertIsNone(cfg["current_matters"])

    def test_chaoxi_autodetect(self):
        home = self.tmp / "home"
        b = home / "Applications/朝夕.app/Contents/MacOS/Chaoxi"
        b.parent.mkdir(parents=True)
        b.write_text("#!/bin/sh\n")
        b.chmod(0o755)
        old = os.environ.get("HOME")
        os.environ["HOME"] = str(home)
        try:
            self.assertEqual(xlys.find_chaoxi(), str(b))
        finally:
            os.environ["HOME"] = old

    def test_generic_prompts_have_no_personal_paths(self):
        for name in ("extract.md", "route.md", "dispatch.md"):
            t = (xlys.SRC_DIR / "prompts" / name).read_text(encoding="utf-8")
            self.assertNotIn("/Users/", t, name)
            self.assertIn("$DATA/prompts/", t, name)
        self.assertNotIn("/Users/", (xlys.SRC_DIR / "prompts/setup.md").read_text(encoding="utf-8"))

    def test_mentions_from_config(self):
        self.write_config(me_names=["阿明"])
        self.assertTrue(xlys.is_protected({"quote": "@阿明 记得交"}))
        self.assertTrue(xlys.is_protected({"quote": "@所有人 周五截止"}))
        self.assertFalse(xlys.is_protected({"quote": "@别人 记得交"}))


if __name__ == "__main__":
    unittest.main()
