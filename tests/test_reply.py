"""早间推送 + 消息回复结掉：编号对号、完成／不用做／明天、拍板按默认只记答复。全部合成数据。"""
import json, os, sys, io, contextlib, sqlite3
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
        os.environ.pop("XLYS_DECISIONS", None); os.environ.pop("XLYS_HERMES_DB", None); super().tearDown()

    def inbound(self, text, source="feishu", role="user", ago=5):
        """合成的消息机器人会话库：一条 ago 秒前、来自 source 通道的消息。"""
        db = self.tmp / "hermes.db"
        con = sqlite3.connect(db)
        con.execute("create table if not exists sessions (id text primary key, source text)")
        con.execute("create table if not exists messages (id integer primary key, session_id text, role text, content text, timestamp real)")
        con.execute("insert or ignore into sessions values (?, ?)", (source, source))
        con.execute("insert into messages (session_id, role, content, timestamp) values (?, ?, ?, ?)",
                    (source, role, text, xlys.now().timestamp() - ago))
        con.commit(); con.close()
        os.environ["XLYS_HERMES_DB"] = str(db)

    def run_reply(self, text, sent_by_user=True):
        if sent_by_user:
            self.inbound(text)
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

    def test_only_real_inbound_message_counts(self):
        """2026-12-02 的真实事故：定时任务里的模型自己写出“2 按默认”并调用本脚本。没有本人入站消息就一件都不记。"""
        self.seed()
        b = brief.build(write_latest=False); push.remember(b)
        rows = xlys.read_json(xlys.path("push-latest.json"))["items"]
        say_n = next(r["n"] for r in rows if r["id"] == "Kb")
        before = self.dec.read_text(encoding="utf-8")
        text = f"{say_n} 按默认"
        cases = [lambda: None,                                            # 会话库里什么都没有
                 lambda: self.inbound(text, source="cron", role="assistant"),  # 定时任务的模型自己写的
                 lambda: self.inbound(text, source="cron"),                # 定时任务会话里的“用户”消息（任务提示词）
                 lambda: self.inbound(text, source="oneshot"),             # 别的 Agent 用命令行代发的
                 lambda: self.inbound(text, ago=3600),                     # 本人一小时前说的，不是这一次
                 lambda: self.inbound("可以")]                              # 本人刚说过别的话
        for prepare in cases:
            prepare()
            rc, out = self.run_reply(text, sent_by_user=False)
            self.assertEqual(rc, 3, out)
            self.assertIn("没有记录", out)
        self.assertNotIn("Kb", app.load_state().get("done", {}))
        self.assertEqual(self.dec.read_text(encoding="utf-8"), before)
        rc, out = self.run_reply(text)                                     # 本人真的在飞书回了
        self.assertEqual(rc, 0, out)
        self.assertIn("Kb", app.load_state()["done"])

    def test_inbound_from_wechat_with_extra_words(self):
        self.seed()
        b = brief.build(write_latest=False); push.remember(b)
        do_n = next(r["n"] for r in xlys.read_json(xlys.path("push-latest.json"))["items"] if r["id"] == "Ka")
        self.inbound(f"{do_n} 完成，谢谢", source="weixin")
        rc, out = self.run_reply(f"{do_n} 完成", sent_by_user=False)
        self.assertEqual(rc, 0, out)
        self.assertIn("Ka", app.load_state()["done"])
