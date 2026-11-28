import json, os
from helpers import Env
import app, duty, merge

# NOW = 2026-11-09 09:00（周一）；下一次交接 = 11/10 07:30
ITEMS = [
    {"source": "wechat", "source_ref": "班级群·11/9 08:00·老师", "quote": "今天 17:00 前交", "title": "交手写作业", "type": "due",
     "dom": "学校", "due": "2026-11-09", "due_note": "今天 17:00 前交", "whose": "mine", "confidence": 0.9, "reason": "@所有人", "mention": True},
    {"source": "wechat", "source_ref": "班级群·11/9 08:10·老师", "quote": "11/11 晚上12点前发邮箱，如需补交", "title": "实验报告补交",
     "type": "due", "dom": "学校", "due": "2026-11-11", "due_note": "晚上12点前发老师邮箱", "whose": "unsure", "confidence": 0.5, "reason": "如需补交"},
    {"source": "wechat", "source_ref": "班级群·11/9 08:20·老师", "quote": "实验报告4 还没填学号", "title": "实验报告4填学号",
     "type": "do", "dom": "学校", "due": None, "whose": "mine", "confidence": 0.9, "reason": "他的文件"},
    {"source": "wechat", "source_ref": "订餐群·11/8 10:00·小周", "quote": "记得开发票", "title": "给小周开发票", "type": "do",
     "dom": "实习", "due": None, "whose": "mine", "confidence": 0.9, "reason": "点名", "mention": True},
    {"source": "wechat", "source_ref": "班级群·11/7 10:00·老师", "quote": "11/8 上午考试", "title": "昨天的考试", "type": "due",
     "dom": "学校", "due": "2026-11-08", "whose": "past", "confidence": 0.9, "reason": "已考完"},
    {"source": "wechat", "source_ref": "AI群·11/9 08:30·甲", "quote": "讲座报名今天 12:00 截止", "title": "讲座报名", "type": "read_opp",
     "dom": "学习", "due": "2026-11-09", "due_note": "报名到 12:00", "whose": "unsure", "confidence": 0.6, "reason": "机会"},
    {"source": "wechat", "source_ref": "AI群·11/8 08:30·乙", "quote": "昨天的直播", "title": "过期直播", "type": "read_learn",
     "dom": "学习", "due": "2026-11-08", "whose": "mine", "confidence": 0.9, "reason": "学"},
] + [{"source": "wechat", "source_ref": f"AI群·11/9 08:4{i}·丙", "quote": f"文章{i}", "title": f"文章{i}", "type": "read_learn",
      "dom": "AI", "due": None, "whose": "mine", "confidence": 0.9, "reason": "学"} for i in range(5)]


class DutyTests(Env):
    def setUp(self):
        super().setUp()
        self.cand_file("20261109-085000.json", ITEMS,
                       scans=[{"source": "wechat", "state": "ok", "range": "合成", "read": "12 条", "found": 12, "note": "合成"}])
        merge.main([])
        self.ids = {v["title"]: k for k, v in self.ledger()["items"].items()}

    def notes(self, **kw):
        (self.data / "duty-notes.json").write_text(json.dumps({"generated": self.NOW, "by": "ai", **kw}, ensure_ascii=False))

    def test_line_only_counts_what_needs_him_before_handover(self):
        d = duty.build_duty()
        self.assertEqual(d["horizon"], "2026-11-10T07:30:00+08:00")
        self.assertEqual([e["title"] for e in d["need"]], ["讲座报名", "交手写作业"])   # 12:00 的窗口排在 17:00 前
        self.assertIn("只有这 2 件需要你", d["line"])
        self.assertTrue(d["need"][0]["window"])
        self.assertEqual(d["need"][1]["when"], "今天 17:00")

    def test_deadline_he_might_not_own_still_shows_and_past_ones_do_not(self):
        d = duty.build_duty()
        school = next(r for r in d["rooms"] if r["dom"] == "学校")
        self.assertEqual(school["next"]["title"], "实验报告补交")     # whose=unsure 也不能藏
        self.assertTrue(school["next"]["claim"])
        self.assertEqual(school["next"]["when"], "后天 24:00")
        titles = json.dumps(d, ensure_ascii=False)
        self.assertNotIn("昨天的考试", titles)
        self.assertNotIn("过期直播", titles)
        self.assertEqual(d["counts"]["expired_reads"], 1)

    def test_rooms_say_until_when_and_shelf_is_capped(self):
        d = duty.build_duty()
        rooms = {r["dom"]: r for r in d["rooms"]}
        self.assertEqual(rooms["学校"]["status"], "今天有 1 件要你")
        self.assertEqual(rooms["实习"]["status"], "没有定了日期的事")
        self.assertEqual([e["title"] for e in rooms["实习"]["loose"]], ["给小周开发票"])
        self.assertEqual(len(d["shelf"]), duty.SHELF_MAX)
        self.assertEqual(d["shelf_more"], 2)

    def test_bundle_merges_same_thing_and_carries_advance(self):
        self.notes(bundles=[{"id": "B-shiyan", "title": "实验报告 1–4 补交", "dom": "学校", "due": "2026-11-11", "time": "24:00",
                             "ids": [self.ids["实验报告补交"], self.ids["实验报告4填学号"]], "basis": "班级群·老师"}],
                   advance={"B-shiyan": {"did": "核对过压缩包，学号已填", "you": "把草稿发到老师邮箱", "artifact": None, "blocked": None, "time": None}})
        d = duty.build_duty()
        school = next(r for r in d["rooms"] if r["dom"] == "学校")
        self.assertEqual([e["title"] for e in school["later"]], ["实验报告 1–4 补交"])
        self.assertEqual(school["loose"], [])                          # 被合并的成员不再单列
        self.assertEqual(len(school["later"][0]["ids"]), 2)
        self.assertEqual(school["later"][0]["advance"]["you"], "把草稿发到老师邮箱")
        self.assertFalse(school["later"][0]["claim"])                  # 有一条确定是他的，整件就不算待认领

    def test_stale_advance_is_dropped_but_bundle_stays(self):
        (self.data / "duty-notes.json").write_text(json.dumps({"generated": "2026-11-06T07:30:00+08:00", "bundles": [
            {"id": "B1", "title": "合并件", "ids": [self.ids["给小周开发票"]]}], "advance": {"B1": {"did": "旧的", "you": "旧的"}}}, ensure_ascii=False))
        e = next(r for r in duty.build_duty()["rooms"] if r["dom"] == "实习")["loose"][0]
        self.assertEqual(e["title"], "合并件")
        self.assertIsNone(e["advance"])

    def test_done_and_not_needed_leave_the_line(self):
        app.apply_action(self.ids["交手写作业"], "done", None)
        app.apply_action(self.ids["讲座报名"], "skip", {"why": "不用做了"})
        d = duty.build_duty()
        self.assertEqual([(e["title"], e["done"]) for e in d["need"]], [("交手写作业", True)])   # 勾掉的留在原地划掉；不用做的离开
        self.assertEqual(d["need_n"], 0)
        self.assertFalse(d["need"][0]["overdue"])
        self.assertIn("没有必须由你处理的事", d["line"])
        self.assertNotIn("交手写作业", duty.render_text(d))
        self.assertEqual(next(r for r in d["rooms"] if r["dom"] == "学校")["now"], [])

    def test_done_on_an_earlier_day_is_gone(self):
        app.apply_action(self.ids["交手写作业"], "done", None)
        os.environ["XLYS_NOW"] = "2026-11-10T09:00:00+08:00"
        self.assertNotIn("交手写作业", json.dumps(duty.build_duty(), ensure_ascii=False))

    def test_overdue_stays_until_he_closes_it(self):
        os.environ["XLYS_NOW"] = "2026-11-09T18:00:00+08:00"
        d = duty.build_duty()
        e = next(x for x in d["need"] if x["title"] == "交手写作业")
        self.assertTrue(e["overdue"])
        self.assertIn("已过点", duty.render_text(d))

    def test_things_due_on_handover_day_are_called_out(self):
        os.environ["XLYS_NOW"] = "2026-11-10T10:00:00+08:00"      # 交接在 11/11 07:30，实验报告 11/11 24:00 到点
        d = duty.build_duty()
        self.assertEqual([e["title"] for e in d["soon"]], ["实验报告补交"])
        self.assertIn("明天到点的还有 1 件", d["line"])
        self.assertNotIn("实验报告补交", [e["title"] for e in d["need"]])

    def test_at_night_the_line_still_covers_the_whole_day(self):
        os.environ["XLYS_NOW"] = "2026-11-11T03:00:00+08:00"      # 凌晨 3 点：实验报告今天 24:00 到点，不能被藏到线后面
        d = duty.build_duty()
        self.assertEqual(d["horizon"], "2026-11-12T07:30:00+08:00")
        self.assertIn("实验报告补交", [e["title"] for e in d["need"]])

    def test_stale_wechat_is_said_with_the_line(self):
        os.environ["XLYS_NOW"] = "2026-11-10T06:00:00+08:00"      # 微信是 11/9 09:00 扫的，过了 21 小时
        d = duty.build_duty()
        self.assertEqual([(x["id"], x["hours"]) for x in d["stale"]], [("wechat", 21)])
        self.assertIn("21 小时前读的", duty.render_text(d))
        os.environ["XLYS_NOW"] = "2026-11-09T12:00:00+08:00"
        self.assertEqual(duty.build_duty()["stale"], [])
        # 真实情况里微信那行常年是 warn（读不全），照样要报
        self.cand_file("20261109-100000.json", [], scans=[{"source": "wechat", "state": "warn", "range": "合成", "read": "1 条", "found": 0,
                                                           "note": "图片读不到", "finished": "2026-11-09T10:00:00+08:00"}])
        merge.main([])
        os.environ["XLYS_NOW"] = "2026-11-10T07:00:00+08:00"
        self.assertEqual([x["id"] for x in duty.build_duty()["stale"]], ["wechat"])

    def test_fresh_never_brings_back_what_he_closed_or_what_has_passed(self):
        self.notes(fresh=[{"title": "交手写作业，今天 17:00 前", "dom": "学校", "due": "2026-11-09", "time": "17:00"},
                          {"title": "明早九点开班会", "dom": "学校", "due": "2026-11-10", "time": "09:00"},
                          {"title": "周五前交压缩包", "dom": "学校", "due": "2026-11-13", "time": None}])
        app.apply_action(self.ids["交手写作业"], "done", None)
        self.assertEqual([f["title"] for f in duty.build_duty()["fresh"]], ["明早九点开班会", "周五前交压缩包"])   # 划掉的那件不回来
        os.environ["XLYS_NOW"] = "2026-11-10T10:00:00+08:00"
        d = duty.build_duty()
        self.assertEqual([f["title"] for f in d["fresh"]], ["周五前交压缩包"])                                   # 过去的不再提
        self.assertEqual(d["notes_label"], "昨天 09:00")
        os.environ["XLYS_NOW"] = "2026-11-12T10:00:00+08:00"
        self.assertEqual(duty.build_duty()["fresh"], [])                                                          # 记录太旧，整份不用

    def test_gaps_are_stated(self):
        d = duty.build_duty()
        self.assertIn("学习通没接入", d["gaps"])
        self.assertIn("前提：", duty.render_text(d))

    def test_ask_tells_where_a_thing_is(self):
        r = duty.ask("给小周开发票")
        self.assertEqual(r["state"], "held")
        self.assertIn("还没定日期", r["say"])
        r = duty.ask("实验报告补交")
        self.assertIn("才需要你，现在不用想", r["say"])
        r = duty.ask("完全不存在的火星旅行")
        self.assertEqual(r["state"], "none")

    def test_artifact_only_reads_inside_advance_dir(self):
        adv = self.data / "advance"; adv.mkdir()
        (adv / "草稿.md").write_text("老师好", encoding="utf-8")
        outside = self.tmp / "secret.txt"; outside.write_text("x")
        self.notes(advance={"A": {"artifact": str(adv / "草稿.md")}, "B": {"artifact": str(outside)},
                            "C": {"artifact": str(adv / ".." / "config.json")}})
        self.assertEqual(duty.artifact("A")["text"], "老师好")
        for k in ("B", "C", "nope"):
            with self.assertRaises(app.ActionError):
                duty.artifact(k)

    def test_clock_parsing(self):
        self.assertEqual(duty.clock_from("11/11 12:00 填共享文档，18:00 前交材料"), "12:00")
        self.assertEqual(duty.clock_from("晚上12点前发老师邮箱"), "24:00")
        self.assertEqual(duty.clock_from("下午3点半"), "15:30")
        self.assertIsNone(duty.clock_from("比赛 11/14–16，两晚"))
        self.assertIsNone(duty.clock_from("只看到这一句，上文多半是 群里有人说的重置卡"))
        self.assertEqual(duty.clock_from("11/10 上午 9:20 开始，地点 A-308"), "09:20")
        self.assertEqual(duty.clock_from("美育讲座报名截止 11/10 17:00"), "17:00")
