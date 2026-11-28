import json, os
from helpers import Env
import app, merge, route, xlys

# NOW = 2026-11-09 09:00（周一）
ITEMS = [
    {"source": "wechat", "source_ref": "课程群·11/4 20:25·老师", "quote": "补交截止 11/9 24:00", "title": "实验报告补交", "type": "due",
     "dom": "学校", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "通知"},
    {"source": "wechat", "source_ref": "班级群·11/9 08:00·班长", "quote": "补办学生证", "title": "补办学生证", "type": "do",
     "dom": "学校", "due": "2026-11-10", "whose": "mine", "confidence": 0.9, "reason": "通知"},
]


class RouteTests(Env):
    def setUp(self):
        super().setUp()
        self.cand_file("20261109-085000.json", ITEMS, scans=[{"source": "wechat", "state": "ok", "range": "合成", "read": "2 条", "found": 2, "note": "合成"}])
        merge.main([])
        self.ids = {v["title"]: k for k, v in self.ledger()["items"].items()}
        adv = self.data / "advance"; adv.mkdir()
        self.draft = adv / "邮件草稿.md"; self.draft.write_text("老师您好", encoding="utf-8")

    def step(self, **kw):
        s = {"id": "S1", "order": 1, "kind": "do", "title": "把实验报告补交邮件发出去", "how": "核对一句后从学校邮箱发出", "minutes": 5,
             "slot": {"kind": "before", "label": "出门前"}, "deadline": "2026-11-09T23:59:00+08:00", "why_here": "回来就过点了",
             "options": None, "prepared": str(self.draft), "item_ids": [self.ids["实验报告补交"]], "confidence": "sure", "source": "课程群"}
        s.update(kw); return s

    def write(self, steps, day="20261109", **extra):
        d = self.data / "route"; d.mkdir(exist_ok=True)
        r = {"date": f"{day[:4]}-{day[4:6]}-{day[6:]}", "generated": self.NOW, "by": "ai", "steps": steps,
             "anchors": [{"order": 0, "time": "11:30", "title": "出发"}], "said": ["11 点半坐车"], **extra}
        (d / f"{day}.json").write_text(json.dumps(r, ensure_ascii=False))
        return r

    def test_next_step_is_first_open_one_and_carries_time_left(self):
        self.write([self.step(), self.step(id="S2", order=2, kind="confirm", title="学生证：你需要补办吗？", how="", prepared=None,
                                         options=[{"label": "不需要", "status": "skip"}, {"label": "需要", "status": "open"}],
                                         item_ids=[self.ids["补办学生证"]], deadline=None, slot={"kind": "gap", "label": "等 AI 的空档"})])
        b = route.build()
        self.assertTrue(b["ok"]); self.assertEqual(b["errors"], [])
        self.assertEqual(b["next"], "S1")
        self.assertEqual(b["steps"][0]["left_minutes"], 899)         # 09:00 → 23:59
        self.assertEqual(b["steps"][0]["prepared_name"], "邮件草稿.md")

    def test_marking_a_step_done_closes_the_ledger_item_and_moves_on(self):
        self.write([self.step(), self.step(id="S2", order=2, title="另一站", item_ids=[], prepared=None)])
        b = route.mark("S1", "done")
        self.assertEqual((b["steps"][0]["status"], b["next"], b["open"]), ("done", "S2", 1))
        self.assertIn(self.ids["实验报告补交"], app.load_state()["done"])
        b = route.mark("S1", "open")                                  # 点错了可以恢复，总账里那条也一起恢复
        self.assertEqual((b["steps"][0]["status"], b["next"]), ("open", "S1"))
        self.assertNotIn(self.ids["实验报告补交"], app.load_state()["done"])

    def test_answering_no_skips_without_counting_as_done(self):
        self.write([self.step(id="S2", kind="confirm", title="学生证：你需要补办吗？", how="", prepared=None, deadline=None,
                              options=[{"label": "不需要", "status": "skip"}], item_ids=[self.ids["补办学生证"]])])
        b = route.mark("S2", "skip", "不需要")
        self.assertEqual((b["steps"][0]["status"], b["steps"][0]["answer"], b["next"]), ("skip", "不需要", None))
        st = app.load_state()
        self.assertIn(self.ids["补办学生证"], st["skip"]); self.assertNotIn(self.ids["补办学生证"], st["done"])

    def test_done_elsewhere_shows_as_done_here(self):
        self.write([self.step()])
        app.apply_action(self.ids["实验报告补交"], "done", None)       # 他在别的视图里勾掉了
        self.assertEqual(route.build()["steps"][0]["status"], "done")

    def test_validate_rejects_what_would_mislead_him(self):
        bad = self.write([self.step(how=""), self.step(id="S1", title="明天 12:00 前填表"),
                          self.step(id="S3", kind="decide", options=None), self.step(id="S4", prepared="/no/such/file.md"),
                          self.step(id="S5", slot={"kind": "14:00", "label": ""}), self.step(id="S6", why_here="")])
        errs = "\n".join(route.validate(bad))
        for needle in ("必须写 how", "id 缺失或重复", "绝对日期", "必须给 options", "文件不存在", "slot 要有", "缺 why_here"):
            self.assertIn(needle, errs)
        self.assertEqual(route.validate(self.write([self.step()])), [])
        self.assertIn("超过 8 个", "\n".join(route.validate(self.write([self.step(id=f"S{i}") for i in range(9)]))))

    def test_before_5am_still_belongs_to_the_previous_day(self):
        self.write([self.step()])
        os.environ["XLYS_NOW"] = "2026-11-10T02:30:00+08:00"          # 凌晨 2 点半：还是 11/9 这一天
        b = route.build()
        self.assertEqual((b["day"], b["stale_from"]), ("2026-11-09", None))
        os.environ["XLYS_NOW"] = "2026-11-10T10:30:00+08:00"          # 第二天上午，今天的还没生成：拿昨天的，并明说
        b = route.build()
        self.assertEqual((b["day"], b["stale_from"]), ("2026-11-10", "2026-11-09"))
        self.assertIn("2026-11-09 的路线", route.render_text(b))
        self.assertEqual(route.main(["today-ok"]), 1)

    def test_no_route_yet_is_said_plainly(self):
        b = route.build()
        self.assertFalse(b["ok"]); self.assertEqual(route.main(["today-ok"]), 1)

    def test_artifact_stays_inside_advance_dir(self):
        outside = self.tmp / "x.md"; outside.write_text("秘密")
        self.write([self.step(), self.step(id="S2", prepared=str(outside))])
        self.assertEqual(route.artifact("S1")["text"], "老师您好")
        with self.assertRaises(app.ActionError): route.artifact("S2")

    def test_context_gives_ai_yesterday_and_open_items(self):
        self.write([self.step()]); route.mark("S1", "done")
        os.environ["XLYS_NOW"] = "2026-11-10T10:00:00+08:00"
        c = route.context()
        self.assertEqual(c["today"], "2026-11-10")
        self.assertEqual(c["yesterday_route"][0]["status"], "done")
        self.assertEqual([i["title"] for i in c["open_items"]], ["补办学生证"])
        self.assertTrue(c["route_file"].endswith("route/20261110.json"))
