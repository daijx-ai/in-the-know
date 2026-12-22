import json, os
from helpers import Env
import app, brief, duty, merge, settle, xlys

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
        self.write_config(wechat={"tiers": {"自己读": ["合成群"]}})
        self.cand_file("20261109-085000.json", ITEMS, wechat_cursor={"合成群": self.NOW},
                       scans=[{"source": "wechat", "state": "ok", "range": "合成", "read": "12 条", "found": 12, "note": "合成"}])
        merge.main([])
        self.ids = {v["title"]: k for k, v in self.ledger()["items"].items()}

    def notes(self, **kw):
        (self.data / "duty-notes.json").write_text(json.dumps({"generated": self.NOW, "by": "ai", **kw}, ensure_ascii=False))

    def test_line_only_counts_what_needs_him_before_handover(self):
        d = duty.build_duty()
        self.assertEqual(d["horizon"], "2026-11-10T07:30:00+08:00")
        self.assertEqual([e["title"] for e in d["need"]], ["交手写作业"])
        self.assertIn("已收录的事项里", d["line"])
        self.assertIn("有 1 件需要你", d["line"])
        self.assertEqual(d["shelf"][0]["title"], "讲座报名")
        self.assertEqual(d["need"][0]["when"], "今天 17:00")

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
        self.assertEqual(d["shelf_more"], 3)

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
        self.assertIn("最早的已确认读取进度是 11/9 09:00", duty.render_text(d))
        os.environ["XLYS_NOW"] = "2026-11-09T12:00:00+08:00"
        self.assertEqual(duty.build_duty()["stale"], [])
        # 读不全时仍报各群进度，不将部分扫描当作全量读到的时间。
        self.cand_file("20261109-100000.json", [], scans=[{"source": "wechat", "state": "warn", "range": "合成", "read": "1 条", "found": 0,
                                                           "note": "图片读不到", "finished": "2026-11-09T10:00:00+08:00"}])
        merge.main([])
        os.environ["XLYS_NOW"] = "2026-11-10T07:00:00+08:00"
        d = duty.build_duty()
        self.assertIn("11/9 09:00", d["stale_note"])
        self.assertIn("不完整", d["stale_note"])
        self.assertNotIn("21 小时前读的", duty.render_text(d))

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
        self.assertIn("后天 24:00", r["say"])
        self.assertIn("认领", r["say"])
        self.assertNotIn("才需要你", r["say"])
        r = duty.ask("完全不存在的火星旅行")
        self.assertEqual(r["state"], "none")

    def assert_recorded(self, q, message):
        r = duty.ask(q)
        self.assertEqual(r["state"], "held", r)
        self.assertIn(message, r["say"])
        self.assertNotIn("拿回来", r["say"])
        self.assertIsNone(r["entry"])

    def test_decision_number_has_its_own_identity(self):
        led = self.ledger()
        for title, n in (("交手写作业", 210), ("给小周开发票", 21)):
            it = led["items"][self.ids[title]]
            it.update(source="assistant", source_ref=f"待我决定·第{n}项", src_done=n==21)
        xlys.write_json(self.data / "ledger.json", led)
        for q in ["第 21 项", "待我决定·第21项", "第２１项还要我拍板吗", "清单上第二十一条还用我拿主意不"]:
            self.assert_recorded(q, "来源已了结")
        self.assertNotIn("已了结", duty.ask("第210项")["say"])
        self.assertIsNone(duty.ask("第219项还需要我确认吗")["hit"])

    def test_ask_card_title_prioritizes_current_same_card(self):
        led = self.ledger()
        for n, title in enumerate(("交手写作业", "给小周开发票")):
            it = led["items"][self.ids[title]]
            it.update(source="assistant", source_ref=f"事项卡·成长/山地调查·{n}",
                      title=f"山地调查：{title}", src_done=n == 0)
        xlys.write_json(self.data / "ledger.json", led)
        self.assertIn("给小周开发票", duty.ask("山地调查")["say"])
        self.assert_recorded("山地调查：交手写作业", "来源已了结")

    def test_ask_source_closed_reopened_then_confirmed_again(self):
        led = self.ledger()
        iid = self.ids["给小周开发票"]
        it = led["items"][iid]
        it.update(source="assistant", src_done=True)
        xlys.write_json(self.data / "ledger.json", led)
        self.assert_recorded("给小周开发票做完了吗", "来源已了结")
        app.apply_action(iid, "reopen", None)
        self.assertIn("还没定日期", duty.ask(it["title"])["say"])
        it["last_seen"] = "2026-11-09T10:00:00+08:00"
        xlys.write_json(self.data / "ledger.json", led)
        self.assert_recorded(it["title"], "来源已了结")

    def test_ask_manual_and_auto_before_and_after_midnight(self):
        title, other = "交手写作业", "给小周开发票"
        iid, oid = self.ids[title], self.ids[other]
        self.notes(advance={iid: {"you": "去交作业"}, oid: {
            "settle": {"kind": "moot", "evidence": "对方取消了"}, "you": "点完成就行。"}})
        app.apply_action(iid, "done", None)
        settle.apply()
        for day in ("09", "10"):
            os.environ["XLYS_NOW"] = f"2026-11-{day}T10:00:00+08:00"
            self.assert_recorded(title, "已完成")
            self.assert_recorded(other, "自动了结")
            self.assertNotIn("已完成", duty.ask(other)["say"])
        app.undo()
        self.assertIn("没定日期", duty.ask(other)["say"])
        self.assertNotIn("点完成", duty.ask(other)["say"])
        app.undo()
        self.assertTrue(duty.ask(title)["entry"]["overdue"])

    def test_ask_skipped_dropped_and_actual_fold(self):
        title = "给小周开发票"
        iid = self.ids[title]
        app.apply_action(iid, "skip", {"why": "别人做了"})
        self.assert_recorded(title, "别人做了")
        app.apply_action(iid, "unskip", None)
        app.apply_action(iid, "drop", {"cond": "周五"})
        self.assert_recorded(title, "周五再出现")
        app.apply_action(iid, "undrop", None)
        self.assertIsNotNone(duty.ask(title)["entry"])
        app.apply_action(iid, "reject", None)
        self.assertTrue(duty.ask(title)["entry"]["claim"], "被点名要保留确认入口")
        folded = "实验报告4填学号"
        led = self.ledger()
        led["items"][self.ids[folded]].update(whose="unsure", source="minutes")
        xlys.write_json(self.data / "ledger.json", led)
        r = duty.ask(folded)
        self.assertEqual(r["state"], "missed")
        self.assertIn("折叠", r["say"])
        self.assertIn("归属", r["say"])
        app.apply_action(r["hit"]["id"], "reject", None)
        self.assert_recorded(folded, "不是你的")
        app.apply_action(r["hit"]["id"], "rescue", None)
        self.assertIn("没定日期", duty.ask(folded)["say"])

    def test_ask_hidden_reads_past_and_bundle_members(self):
        title = duty.build_duty()["shelf_rest"][0]["title"]
        r = duty.ask(title)
        self.assertIn("待读", r["say"])
        self.assertEqual(r["entry"]["title"], title)
        self.assert_recorded("过期直播", "已过")
        self.assert_recorded("昨天的考试", "已过")
        i, j = self.ids["交手写作业"], self.ids["实验报告4填学号"]
        self.notes(bundles=[{"id": "B1", "ids": [i, j], "title": "交材料"}])
        app.apply_action(i, "done", None)
        self.assert_recorded("交手写作业", "已完成")
        self.assertEqual(duty.ask("实验报告4填学号")["entry"]["id"], "B1")

    def test_ask_claim_is_not_a_commitment(self):
        title = "实验报告补交"
        iid = self.ids[title]
        self.notes(advance={iid: {"actor": "you", "you": "提交报告"}})
        app.apply_action(iid, "setdue", {"date": "2026-11-09"})
        r = duty.ask(title)
        self.assertIn("认领", r["say"])
        self.assertNotIn("提交报告", r["say"])
        b = brief.build(write_latest=False)
        g, row = next((g["key"], e) for g in b["groups"] for e in g["items"] if e["id"] == iid)
        self.assertEqual(g, "say")
        self.assertIn("确认", row["you"])
        app.apply_action(iid, "accept", None)
        self.assertIn("提交报告", duty.ask(title)["say"])

    def test_ask_reports_incomplete_sources_and_undated_claims(self):
        self.write_config(sources={"assistant": True})
        xlys.append_jsonl(self.data / "scanlog.jsonl", xlys.scanlog_row("assistant", self.NOW, "warn", note="部分读不到"))
        r = app.forgot("完全不存在的火星旅行")
        self.assertIn(xlys.SOURCE_NAMES["assistant"], r["unchecked"])
        self.assertIn(xlys.SOURCE_NAMES["assistant"], duty.ask(r["q"])["say"])
        title = "给小周开发票"
        led = self.ledger()
        led["items"][self.ids[title]]["whose"] = "unsure"
        xlys.write_json(self.data / "ledger.json", led)
        r = duty.ask(title)
        self.assertIn("没定日期", r["say"])
        self.assertIn("认领", r["say"])
        self.assertIn("实习：1 件待认领", duty.render_text())
        self.assertNotIn("其他都不用想", duty.build_duty()["line"])

    def test_ask_current_schedule_only_and_pending_completion(self):
        title = "给小周开发票"
        iid = self.ids[title]
        led, st = self.ledger(), app.load_state()
        st["sched"][iid] = {"date": "2026-11-08", "label": "昨天", "request_id": "test"}
        app.save_state(st)
        link = {"item_id": "S", "date": "2026-11-08", "occurrence_id": "S:2026-11-08",
                "completed": True, "repeat_rule": "none", "observed_at": self.NOW}
        led["links"]["test"] = link
        xlys.write_json(self.data / "ledger.json", led)
        self.assert_recorded(title, "朝夕里已勾选完成")
        st["reopened"][iid] = self.NOW
        app.save_state(st)
        self.assertIn("未核实", duty.ask(title)["say"])
        link.update(completed=False, observed_at="2026-11-09T09:05:00+08:00")
        xlys.write_json(self.data / "ledger.json", led)
        self.assertIn("已过点", duty.ask(title)["say"])

    def test_ask_unconfirmed_recording_and_source_only(self):
        title = "给小周开发票"
        recording = {"kind": "summary", "speaker": "unknown", "confirmed": False, "ref": "合成讨论 09:00"}
        self.notes(advance={self.ids[title]: {"recording": recording, "you": "兑现你答应的事"}})
        r = duty.ask(title)
        self.assertNotIn("兑现", r["say"])
        self.assertIn("未确认", r["say"])
        xlys.write_json(xlys.path("raw", "minutes", "20261109.json"), {"minutes": [
            {"title": "合成讨论", "todos": [{"content": "采买年会道具"}]}]})
        r = duty.ask("采买年会道具")
        self.assertEqual(r["state"], "missed")
        self.assertIn("归属待核", r["say"])
        self.assertNotIn("我漏了", r["say"])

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

    def test_day_only_is_open_until_the_day_changes(self):
        self.notes(fresh=[{"title": "合成报名", "due": "2026-11-09"}])
        os.environ["XLYS_NOW"] = "2026-11-09T23:59:45+08:00"
        self.assertEqual(duty.build_duty()["fresh"][0]["when"], "今天")
        os.environ["XLYS_NOW"] = "2026-11-10T00:00:00+08:00"
        self.assertFalse(duty.build_duty()["fresh"])

    def test_clock_parsing(self):
        self.assertEqual(duty.clock_from("11/11 12:00 填共享文档，18:00 前交材料"), "12:00")
        self.assertEqual(duty.clock_from("晚上12点前发老师邮箱"), "24:00")
        self.assertEqual(duty.clock_from("下午3点半"), "15:30")
        self.assertIsNone(duty.clock_from("比赛 11/14–16，两晚"))
        self.assertIsNone(duty.clock_from("只看到这一句，上文多半是 群里有人说的重置卡"))
        self.assertEqual(duty.clock_from("11/10 上午 9:20 开始，地点 A-308"), "09:20")
        self.assertEqual(duty.clock_from("美育讲座报名截止 11/10 17:00"), "17:00")
