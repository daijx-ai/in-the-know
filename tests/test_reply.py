"""早间推送 + 消息回复结掉：编号对号、完成／不用做／明天、拍板按默认只记答复。全部合成数据。"""
import json, os, sys, io, contextlib
from helpers import Env
import push, reply, brief, app, xlys


class ReplyTest(Env):
    def seed(self):
        led = {"version": 1, "items": {
            "Ka": {"id": "Ka", "title": "交作业", "type": "due", "dom": "学校", "due": "2026-11-09", "due_note": "", "source": "wechat",
                   "source_ref": "班级群·11/9 08:00·班长", "whose": "mine", "confidence": 0.9, "mention": True, "refs": [], "history": [], "why": []},
            "Kb": {"id": "Kb", "title": "拍板：要不要停服务", "type": "decide", "dom": "AI", "due": "2026-11-09", "due_note": "", "source": "assistant",
                   "source_ref": "待我决定·第3项", "whose": "mine", "confidence": 0.9, "mention": True, "refs": [], "history": [], "why": []}}}
        xlys.write_json(xlys.path("ledger.json"), led)
        self.dec = self.tmp / "待我决定.md"; self.dec.write_text("# 待我决定\n", encoding="utf-8")
        os.environ["XLYS_DECISIONS"] = str(self.dec)

    def tearDown(self):
        os.environ.pop("XLYS_DECISIONS", None); super().tearDown()

    def run_reply(self, text):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = reply.main([text])
        return rc, buf.getvalue()

    def test_numbers_map_to_pushed_items(self):
        self.seed()
        b = brief.build(write_latest=False)
        text = push.render(b); push.remember(b)
        self.assertIn("1 完成", text)
        rows = xlys.read_json(xlys.path("push-latest.json"))["items"]
        say_n = next(r["n"] for r in rows if r["id"] == "Kb"); do_n = next(r["n"] for r in rows if r["id"] == "Ka")
        rc, out = self.run_reply(f"{do_n} 完成，{say_n} 按默认")
        self.assertEqual(rc, 0, out)
        st = app.load_state()
        self.assertIn("Ka", st["done"]); self.assertIn("Kb", st["done"])
        self.assertIn("第 3 项", self.dec.read_text(encoding="utf-8"))
        self.assertIn("本人已答、待执行", self.dec.read_text(encoding="utf-8"))

    def test_default_rejected_for_non_decision_and_unknown_text(self):
        self.seed()
        b = brief.build(write_latest=False); push.remember(b)
        do_n = next(r["n"] for r in xlys.read_json(xlys.path("push-latest.json"))["items"] if r["id"] == "Ka")
        rc, out = self.run_reply(f"{do_n} 按默认")
        self.assertIn("不适用", out); self.assertNotIn("Ka", app.load_state()["done"])
        self.assertEqual(self.run_reply("好的谢谢")[0], 2)

    def test_no_recent_push(self):
        self.seed()
        self.assertEqual(self.run_reply("1 完成")[0], 2)
