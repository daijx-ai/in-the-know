"""改期：排进朝夕某一天（brief.act reschedule）、bundle 只建一条、朝夕失败不改本地、飞书回复改期。
全部合成数据，朝夕只走 tests/fakes/fake_chaoxi.py。NOW = 2026-11-09 09:00（周一）。"""
import contextlib, io, json, os, threading, urllib.request, urllib.error
from datetime import datetime
from http.server import ThreadingHTTPServer
from unittest import mock
from helpers import Env
from test_brief import BriefEnv
import app, brief, push, reply, serve, xlys

TZ = xlys.TZ


def at(s):
    return datetime.fromisoformat(s).replace(tzinfo=TZ)


class ResolveWhenTests(Env):
    def r(self, when, now, **kw):
        return brief.resolve_when(when, kw.get("date"), kw.get("time"), at(now))

    def test_each_when_including_weekend_and_month_edges(self):
        cases = [  # (现在, when, 期望日期, 期望时刻)
            ("2026-11-25T09:00", "tonight", "2026-11-25", "20:00"),   # 周三
            ("2026-11-25T09:00", "tomorrow", "2026-11-26", None),
            ("2026-11-25T09:00", "weekend", "2026-11-28", None),
            ("2026-11-25T09:00", "nextmon", "2026-11-30", None),
            ("2026-11-27T09:00", "weekend", "2026-11-28", None),       # 周五 → 明天周六
            ("2026-11-28T09:00", "weekend", "2026-12-05", None),       # 周六 → 下周六，跨月
            ("2026-11-29T09:00", "weekend", "2026-12-05", None),       # 周日 → 下周六
            ("2026-11-29T09:00", "nextmon", "2026-11-30", None),       # 周日 → 明天就是下周一
            ("2026-11-30T09:00", "nextmon", "2026-12-07", None),       # 周一 → 七天后
            ("2026-11-30T09:00", "tomorrow", "2026-12-01", None),      # 跨月
            ("2026-12-31T09:00", "tomorrow", "2027-01-01", None),      # 跨年
            ("2026-12-31T09:00", "weekend", "2027-01-02", None),
        ]
        for now, when, d, t in cases:
            self.assertEqual(self.r(when, now), (d, t), f"{now} {when}")

    def test_date_option_and_bad_input(self):
        self.assertEqual(self.r("date", "2026-11-25T09:00", date="2026-12-02"), ("2026-12-02", None))
        self.assertEqual(self.r("date", "2026-11-25T09:00", date="2026-12-02", time="9:05"), ("2026-12-02", "09:05"))
        self.assertEqual(self.r("date", "2026-11-25T09:00", date="2026-11-25", time="18:00"), ("2026-11-25", "18:00"))
        for kw in ({"date": "2026-11-24"}, {"date": "2026-11-25", "time": "08:00"}, {"date": "12/2"}, {"date": "2026-12-02", "time": "25:00"}, {}):
            with self.assertRaises(app.ActionError, msg=str(kw)):
                self.r("date", "2026-11-25T09:00", **kw)
        with self.assertRaises(app.ActionError):
            self.r("tonight", "2026-11-25T20:30")      # 过了今晚 20:00
        with self.assertRaises(app.ActionError):
            self.r("someday", "2026-11-25T09:00")


class RescheduleTests(BriefEnv):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(app, "start_refresh", lambda *a, **k: {})   # 不在测试里起后台重扫
        p.start(); self.addCleanup(p.stop)

    def item(self, iid, b=None):
        b = b or brief.build(write_latest=False)
        return next((x for g in b["groups"] for x in g["items"] if x["id"] == iid), None)

    def calls(self, mode):
        return [c for c in self.cx()["calls"] if c["mode"] == mode]

    def test_single_capture_then_update_then_undo_deletes(self):
        iid = self.ids["教务处签字"]
        self.assertIn("reschedule", self.item(iid)["actions"])
        self.assertNotIn("tomorrow", self.item(iid)["actions"])
        self.assertIsNone(self.item(iid)["scheduled"])
        undo_n = len(app.load_undo())

        b = brief.act(iid, "reschedule", {"when": "tonight"})
        self.assertEqual(b["label"], "已排进朝夕：今天 20:00")
        x = self.item(iid, b)
        self.assertIn(x["title"], self.groups(b)["you"], "仍按原分组")
        self.assertEqual(x["scheduled"], {"date": "2026-11-09", "time": "20:00", "label": "今天 20:00"})
        self.assertEqual(x["when"], "已排 今天 20:00")
        self.assertEqual(x["due"], "2026-11-09T20:00:00+08:00"); self.assertFalse(x["overdue"])
        self.assertEqual(len(self.calls("--capture")), 1)
        cx = self.cx()["items"]
        self.assertEqual(len(cx), 1); self.assertEqual((cx[0]["date"], cx[0]["time"]), ("2026-11-09", "20:00"))

        b = brief.act(iid, "reschedule", {"when": "tomorrow"})                 # 再改：update，不新建
        self.assertEqual(b["label"], "已排进朝夕：明天")
        self.assertEqual(len(self.calls("--capture")), 1)
        self.assertEqual([c["req"]["op"] for c in self.calls("--change")], ["update"])
        cx = self.cx()["items"]
        self.assertEqual(len(cx), 1); self.assertEqual((cx[0]["date"], cx[0]["time"]), ("2026-11-10", None))
        self.assertEqual(self.item(iid, b)["when"], "已排 明天")

        b = brief.act(iid, "reschedule", {"when": "date", "date": "2026-12-02", "time": "14:30"})
        self.assertEqual(b["label"], "已排进朝夕：12/2 14:30")
        self.assertIsNone(self.item(iid, b), "排到交接之后：不在今天的简报里，朝夕到那天会提醒")
        self.assertEqual(len(self.cx()["items"]), 1)
        self.assertEqual(len(app.load_undo()), undo_n + 3, "每次改期一步撤销")

        app.undo()
        self.assertEqual((self.cx()["items"][0]["date"], self.cx()["items"][0]["time"]), ("2026-11-10", None))
        app.undo()
        self.assertEqual((self.cx()["items"][0]["date"], self.cx()["items"][0]["time"]), ("2026-11-09", "20:00"))
        app.undo()
        self.assertEqual(self.cx()["items"], [], "撤销第一次改期：朝夕那条删掉")
        self.assertEqual(self.state()["sched"], {})

    def test_cross_day_capture_follows_only_its_own_request(self):
        import collect
        iid = self.ids["教务处签字"]
        brief.act(iid, "reschedule", {"when": "tomorrow"})
        cx = self.cx()
        captured = cx["items"][0]
        captured["completed"] = True
        for minute, date, request, done in [(1, "2026-11-10", "xlys-other", False),
                                             (2, "2026-11-10", captured["capture_request_id"], True),
                                             (3, "2026-11-09", captured["capture_request_id"], True)]:   # 挪了一天再勾，还是这件事
            os.environ["XLYS_NOW"] = f"2026-11-11T09:0{minute}:00+08:00"
            captured.update(date=date, capture_request_id=request)
            self.cx_state.write_text(json.dumps(cx))
            collect.main(["--only", "chaoxi"])
            self.merge()
            self.assertEqual(self.item(iid) is None, done)
            self.assertEqual(iid in app.build_view()["S"]["done"], done)
        self.assertEqual(len(self.calls("--capture")), 1)

    def test_scheduled_overdue_follows_scheduled_time(self):
        iid = self.ids["教务处签字"]
        brief.act(iid, "reschedule", {"when": "tonight"})
        os.environ["XLYS_NOW"] = "2026-11-09T21:00:00+08:00"
        x = self.item(iid)
        self.assertTrue(x["overdue"]); self.assertEqual(x["when"], "已排 今天 20:00")

    def test_bundle_gets_one_chaoxi_entry(self):
        os.environ["XLYS_NOW"] = "2026-11-09T08:00:00+08:00"
        self.notes(advance={"B-shetuan": {"did": "社长要名单", "you": "在群里接龙"}})
        a, c = self.ids["社团活动报名"], self.ids["社团活动交钱"]
        b = brief.act("B-shetuan", "reschedule", {"when": "tomorrow"})
        self.assertEqual(len(self.calls("--capture")), 1)
        self.assertEqual(len(self.cx()["items"]), 1)
        st = self.state()
        self.assertEqual(len([m for m in (a, c) if m in st["sched"]]), 1, "只有一个成员排进朝夕")
        self.assertEqual((st["dues"][a], st["dues"][c]), ("2026-11-10", "2026-11-10"), "其余成员记同样的日期")
        x = self.item("B-shetuan", b)
        self.assertEqual(x["when"], "已排 明天"); self.assertEqual(x["scheduled"]["date"], "2026-11-10")
        self.assertIn("社团活动报名 + 交钱", self.groups(b)["you"])

        brief.act("B-shetuan", "reschedule", {"when": "tonight"})              # 再改：还是那一条
        self.assertEqual(len(self.calls("--capture")), 1)
        self.assertEqual(len(self.cx()["items"]), 1)
        self.assertEqual(self.cx()["items"][0]["date"], "2026-11-09")
        brief.act("B-shetuan", "done")
        self.assertTrue(self.cx()["items"][0]["completed"], "完成时朝夕里也勾掉")
        app.undo(); app.undo(); app.undo()
        self.assertEqual(self.cx()["items"], [])
        st = self.state()
        self.assertEqual(st["sched"], {}); self.assertNotIn(a, st["dues"]); self.assertNotIn(c, st["dues"])

    def test_chaoxi_failure_changes_nothing_locally(self):
        os.environ["XLYS_NOW"] = "2026-11-09T08:00:00+08:00"
        self.notes(advance={"B-shetuan": {"did": "社长要名单", "you": "在群里接龙"}})
        before = (self.data / "state.json").read_text() if (self.data / "state.json").exists() else None
        undo_n = len(app.load_undo())
        os.environ["FAKE_CHAOXI_FAIL"] = "1"
        for iid in (self.ids["教务处签字"], "B-shetuan"):
            with self.assertRaises(app.ChaoxiError) as cm:
                brief.act(iid, "reschedule", {"when": "weekend"})
            self.assertIn("本地没有改动", str(cm.exception))
        after = (self.data / "state.json").read_text() if (self.data / "state.json").exists() else None
        self.assertEqual(before, after)
        self.assertEqual(len(app.load_undo()), undo_n)
        os.environ.pop("FAKE_CHAOXI_FAIL")
        self.assertEqual(self.cx()["items"], [])

    def test_legacy_tomorrow_still_local_only(self):
        iid = self.ids["教务处签字"]
        b = brief.act(iid, "tomorrow")
        self.assertEqual(self.state()["dues"][iid], "2026-11-10")
        self.assertEqual(self.item(iid, b)["when"], "明天")
        self.assertEqual(self.calls("--capture") + self.calls("--change"), [])

    def test_native_chaoxi_checklist_is_not_rescheduled(self):
        iid = self.ids["教务处签字"]
        led = self.ledger(); led["items"][iid]["chaoxi"] = {"item_id": "CX-1", "kind": "checklist"}
        (self.data / "ledger.json").write_text(json.dumps(led, ensure_ascii=False))
        self.assertNotIn("reschedule", self.item(iid)["actions"])
        with self.assertRaises(app.ActionError):
            brief.act(iid, "reschedule", {"when": "weekend"})
        self.assertEqual(self.calls("--capture"), [])

    def test_bad_when_is_rejected(self):
        with self.assertRaises(app.ActionError):
            brief.act(self.ids["教务处签字"], "reschedule", {"when": "date", "date": "2026-11-01"})
        self.assertEqual(self.calls("--capture"), [])

    def test_http_body_carries_when(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), serve.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/brief/act"

        def post(body):
            r = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(r) as f: return f.status, json.loads(f.read())
            except urllib.error.HTTPError as e:
                with e: return e.code, json.loads(e.read())
        iid = self.ids["教务处签字"]
        code, b = post({"id": iid, "act": "reschedule", "when": "tonight"})
        self.assertEqual(code, 200); self.assertEqual(b["label"], "已排进朝夕：今天 20:00")
        self.assertEqual(self.item(iid, b)["scheduled"]["time"], "20:00")
        os.environ["FAKE_CHAOXI_FAIL"] = "1"
        code, j = post({"id": iid, "act": "reschedule", "when": "tomorrow"})
        self.assertEqual(code, 409); self.assertIn("朝夕", j["error"])   # 朝夕没写成：沿用 serve.py 的 409
        os.environ.pop("FAKE_CHAOXI_FAIL")


class ReplyRescheduleTests(BriefEnv):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(app, "start_refresh", lambda *a, **k: {})
        p.start(); self.addCleanup(p.stop)
        q = mock.patch.object(reply, "from_real_inbound", lambda text: True)   # 来源校验在 test_reply.py 里测
        q.start(); self.addCleanup(q.stop)

    def run_reply(self, text):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = reply.main([text])
        return rc, buf.getvalue()

    def test_parse_reschedule_words(self):
        os.environ["XLYS_NOW"] = "2026-11-25T09:00:00+08:00"
        R = "reschedule"
        cases = {
            "3 今晚": [(3, R, {"when": "tonight"})], "3 明天": [(3, R, {"when": "tomorrow"})],
            "3 周末": [(3, R, {"when": "weekend"})], "3 下周": [(3, R, {"when": "nextmon"})],
            "3 12.2": [(3, R, {"when": "date", "date": "2026-12-02"})], "3 12-2": [(3, R, {"when": "date", "date": "2026-12-02"})],
            "3 12月2日": [(3, R, {"when": "date", "date": "2026-12-02"})], "3 1.5": [(3, R, {"when": "date", "date": "2027-01-05"})],
            "1 完成，2、3 周末": [(1, "done", None), (2, R, {"when": "weekend"}), (3, R, {"when": "weekend"})],
            "3 13.40": [],
        }
        for text, want in cases.items():
            self.assertEqual(reply.parse(text), want, text)

    def test_reply_weekend_writes_chaoxi(self):
        b = brief.build(write_latest=False)
        text = push.render(b); push.remember(b)
        self.assertIn("3 周末", text)
        self.assertEqual(len([ln for ln in text.splitlines() if "直接回复" in ln]), 1, "提示保持一行")
        rows = xlys.read_json(xlys.path("push-latest.json"))["items"]
        n = next(r["n"] for r in rows if r["id"] == self.ids["教务处签字"])
        rc, out = self.run_reply(f"{n} 周末")
        self.assertEqual(rc, 0, out)
        self.assertIn("已排进朝夕：周六", out)
        cx = self.cx()["items"]
        self.assertEqual(len(cx), 1); self.assertEqual(cx[0]["date"], "2026-11-14")
        rc, out = self.run_reply(f"{n} 明天")                     # “明天”也写朝夕：改同一条
        self.assertIn("已排进朝夕：明天", out)
        self.assertEqual(len(self.cx()["items"]), 1); self.assertEqual(self.cx()["items"][0]["date"], "2026-11-10")
        os.environ["FAKE_CHAOXI_FAIL"] = "1"
        rc, out = self.run_reply(f"{n} 下周")
        self.assertIn("没记上", out); self.assertIn("朝夕", out)
        os.environ.pop("FAKE_CHAOXI_FAIL")


if __name__ == "__main__":
    import unittest; unittest.main()
