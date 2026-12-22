"""朝夕前几天没勾的一次性日程：第二天收进心里有数；替他结掉时朝夕那条也勾上；点完成也能勾上。全部合成数据。"""
import json, os
from helpers import Env
import xlys


class ChaoxiPast(Env):
    def setUp(self):
        super().setUp()
        self.chaoxi([
            {"id": "OLD1", "title": "去礼堂领奖", "date": "2026-11-08", "time": "07:40", "duration_minutes": 0, "repeat_rule": "none"},
            {"id": "OLD2", "title": "已经勾过的", "date": "2026-11-08", "time": "09:00", "duration_minutes": 0, "repeat_rule": "none", "completed": True},
            {"id": "DAILY", "title": "睡前背书", "date": "2026-11-01", "time": "22:00", "duration_minutes": 30, "repeat_rule": "daily"},
        ])

    def collect_merge(self):
        import collect
        collect.main(["--only", "chaoxi"])
        self.merge()
        return json.loads(xlys.path("ledger.json").read_text())

    def past(self, led):
        return [i for i in led["items"].values() if i.get("source") == "chaoxi" and i["source_ref"].startswith("日程·")]

    def test_only_unticked_one_time_past_entries_come_in(self):
        rows = self.past(self.collect_merge())
        self.assertEqual([r["title"] for r in rows], ["去礼堂领奖"])
        self.assertEqual(rows[0]["due"], "2026-11-08")
        self.assertEqual(rows[0]["chaoxi"]["kind"], "schedule")

    def test_settle_ticks_chaoxi_too(self):
        led = self.collect_merge()
        iid = self.past(led)[0]["id"]
        xlys.write_json(xlys.path("duty-notes.json"), {"generated": self.NOW, "by": "ai", "bundles": [], "fresh": [],
                        "advance": {iid: {"did": "录音里 11/8 到场领了奖", "you": "", "actor": "you",
                                          "settle": {"kind": "done", "evidence": "录音·11/8 10:02 颁奖现场"}}}})
        import settle
        rows = settle.apply()
        self.assertEqual(len(rows), 1)
        old = next(i for i in self.cx()["items"] if i["id"] == "OLD1")
        self.assertTrue(old.get("completed"), "朝夕那条应该被勾上")

    def test_tap_done_ticks_chaoxi(self):
        import app
        led = self.collect_merge()
        iid = self.past(led)[0]["id"]
        app.apply_action(iid, "done", {})
        old = next(i for i in self.cx()["items"] if i["id"] == "OLD1")
        self.assertTrue(old.get("completed"))


class ChaoxiNativeReschedule(Env):
    """朝夕原有、过点没勾的日程：改期改的是朝夕里那一条，不新建；撤销改回去；到新日期又没勾也不重复。"""
    def setUp(self):
        super().setUp()
        from unittest import mock
        import app
        p = mock.patch.object(app, "start_refresh", lambda *a, **k: {})
        p.start(); self.addCleanup(p.stop)
        self.chaoxi([{"id": "OLD1", "title": "去礼堂领奖", "date": "2026-11-08", "time": "07:40",
                      "duration_minutes": 15, "repeat_rule": "none"}])

    def scan(self):
        import collect
        collect.main(["--only", "chaoxi"])
        self.merge()
        return json.loads(xlys.path("ledger.json").read_text())

    def row(self, iid):
        import brief
        b = brief.build(write_latest=False)
        return next((x for g in b["groups"] for x in g["items"] if x["id"] == iid), None)

    def test_reschedule_updates_original_and_undoes(self):
        import app, brief
        led = self.scan()
        iid = next(i["id"] for i in led["items"].values() if i.get("source") == "chaoxi")
        self.assertIn("reschedule", self.row(iid)["actions"])

        b = brief.act(iid, "reschedule", {"when": "tomorrow"})
        self.assertEqual(b["label"], "已改到 明天 07:40 · 朝夕里那条也改了")
        cx = self.cx()
        self.assertEqual([c["mode"] for c in cx["calls"] if c["mode"] != "--query"], ["--change"], "不新建")
        self.assertEqual(cx["calls"][-1]["req"]["fields"], {"date": "2026-11-10"}, "没给时刻：不动原来的时刻")
        self.assertEqual(len(cx["items"]), 1)
        self.assertEqual((cx["items"][0]["date"], cx["items"][0]["time"]), ("2026-11-10", "07:40"))
        x = self.row(iid)
        self.assertEqual(x["when"], "已排 明天 07:40"); self.assertFalse(x["overdue"])

        brief.act(iid, "reschedule", {"when": "tonight"})                      # 再改：还是那一条
        self.assertEqual((self.cx()["items"][0]["date"], self.cx()["items"][0]["time"]), ("2026-11-09", "20:00"))
        app.undo()
        self.assertEqual((self.cx()["items"][0]["date"], self.cx()["items"][0]["time"]), ("2026-11-10", "07:40"))
        app.undo()
        it = self.cx()["items"][0]
        self.assertEqual((it["date"], it["time"], it["duration_minutes"]), ("2026-11-08", "07:40", 15), "撤销：原样改回")
        self.assertEqual(self.state()["sched"], {})
        self.assertEqual(len(self.cx()["items"]), 1)

    def state(self):
        import app
        return app.load_state()

    def first(self, led):
        return next(i["id"] for i in led["items"].values() if i.get("source") == "chaoxi")

    def test_missed_again_on_new_day_stays_one(self):
        import brief
        iid = self.first(self.scan())
        brief.act(iid, "reschedule", {"when": "tomorrow"})
        os.environ["XLYS_NOW"] = "2026-11-11T09:00:00+08:00"                 # 11/10 又没勾
        led = self.scan()
        rows = [i for i in led["items"].values() if i.get("source") == "chaoxi"]
        self.assertEqual(len(rows), 1, "同一条朝夕日程只算一件挂念")
        self.assertEqual(rows[0]["due"], "2026-11-10", "日期跟着朝夕改")
        self.assertTrue(self.row(iid)["overdue"])

    def test_ticked_in_chaoxi_on_new_day_counts_done(self):
        import app, brief
        iid = self.first(self.scan())
        brief.act(iid, "reschedule", {"when": "tomorrow"})
        s = self.cx(); s["items"][0]["completed"] = True                   # 他在朝夕里勾了
        self.cx_state.write_text(json.dumps(s, ensure_ascii=False))
        os.environ["XLYS_NOW"] = "2026-11-10T21:00:00+08:00"
        led = self.scan()
        st = self.state()
        self.assertTrue(app.is_done(app.all_items(led, st)[iid], st, led)[0])
        self.assertIsNone(self.row(iid), "勾掉了就不再出现在简报里")

    def moved(self):
        import brief
        iid = self.first(self.scan())
        brief.act(iid, "reschedule", {"when": "tomorrow"})
        os.environ["XLYS_NOW"] = "2026-11-11T09:00:00+08:00"
        return iid

    def tick(self, **changes):
        cx = self.cx()
        cx["items"][0].update({"completed": True, **changes})
        self.cx_state.write_text(json.dumps(cx))

    def test_first_refresh_after_midnight_uses_only_query(self):
        import app
        iid = self.moved()
        self.tick(title="改过标题")
        state, undo = self.state(), app.load_undo()
        before = len(self.cx()["calls"])
        app._run_refresh("chaoxi")
        self.assertTrue(app.refresh_status()["ok"])
        self.assertEqual([r["mode"] for r in self.cx()["calls"][before:]], ["--query"])
        self.assertEqual((self.state(), app.load_undo()), (state, undo))
        self.assertEqual(app.build_view()["S"]["done"].get(iid), "朝夕里已勾")
        self.assertIsNone(self.row(iid))
        self.assertEqual(len(self.ledger()["items"]), 1)
        self.tick(completed=False)
        os.environ["XLYS_NOW"] = "2026-11-11T09:01:00+08:00"
        self.scan()
        self.assertTrue(self.row(iid)["overdue"])
        self.assertNotIn("未核实", str(self.row(iid)))

    def test_no_inference_from_title_date_repeat_or_skipped_occurrence(self):
        import app
        from unittest.mock import patch
        iid = self.moved()
        day = "2026-11-10"
        target = {**self.cx()["items"][0], "date": day, "completed": True,
                  "occurrence_id": "OLD1:" + day, "tentative": False, "feishu_readonly": False}
        cases = [
            [{"id": "OTHER", "occurrence_id": "OTHER:" + day}],
            [{"date": "2026-11-09"}], [{"occurrence_id": "OTHER:2026-11-10"}],
            [{"repeat_rule": "weekly"}], [{"repeat_rule": None}], [{"completed": "true"}],
            [{"completed": None}], [{"tentative": True}], [{"feishu_readonly": True}],
            [{"occurrence_id": None}], [{}, {"completed": False}], [], [{}],
        ]
        for n, changes in enumerate(cases):
            with self.subTest(changes=changes):
                os.environ["XLYS_NOW"] = f"2026-11-11T10:{n:02d}:00+08:00"
                # 前一次明确完成，本轮证据不明时，不能沿用旧勾。
                led = self.ledger()
                led["links"]["cx:OLD1"] = {**target, "item_id": "OLD1"}
                led["items"][iid]["src_done"] = False
                xlys.write_json(self.data / "ledger.json", led)
                q = {"ok": True, "days": [{"date": day, "schedule": [{**target, **c} for c in changes],
                     "skipped": [target] if changes == [{}] else []}]}
                with patch("collect.run_json", return_value=q), patch("app.chaoxi_peek", side_effect=app.ChaoxiError("看不到")):
                    self.scan()
                self.assertNotIn(iid, app.build_view()["S"]["done"])
                self.assertIn("未核实", self.row(iid)["you"] or "")

    def test_local_reopen_skip_and_undo_win_over_cached_completion(self):
        import app
        iid = self.moved()
        self.tick()
        self.scan()
        self.assertIsNone(self.row(iid))
        os.environ["XLYS_NOW"] = "2026-11-11T10:00:00+08:00"
        app.apply_action(iid, "reopen", None)
        self.assertIsNotNone(self.row(iid))
        app.apply_action(iid, "skip", {"why": "不用做了"})
        self.assertNotIn(iid, app.build_view()["S"]["done"])
        self.assertIsNone(self.row(iid))
        app.undo()
        self.assertIsNotNone(self.row(iid))
        os.environ["XLYS_NOW"] = "2026-11-11T11:00:00+08:00"
        self.tick()
        self.scan()
        self.assertIsNone(self.row(iid), "重新打开后有新的确切完成证据")

    def test_undo_completion_invalidates_scan_before_next_refresh(self):
        import app
        iid = self.moved()
        app.apply_action(iid, "done", None)
        self.scan()
        app.undo()
        self.assertFalse(self.cx()["items"][0]["completed"])
        self.assertIsNotNone(self.row(iid))

    def test_undone_schedule_does_not_follow_old_instance(self):
        import app
        iid = self.moved()
        self.tick()
        self.scan()
        app.undo()
        self.assertNotIn(iid, self.state()["sched"])
        self.assertIsNotNone(self.row(iid))

    def test_completion_beyond_query_range_is_looked_up_but_not_after_failed_query(self):
        iid = self.moved()
        self.scan()
        self.assertTrue(self.row(iid)["overdue"])
        self.tick()
        os.environ["XLYS_NOW"] = "2026-11-20T10:00:00+08:00"
        from unittest.mock import patch
        import collect
        with patch.object(collect, "_chaoxi_back", lambda cfg, today: today):   # 那天已经在这次查询的范围外
            self.scan()
        self.assertIsNone(self.row(iid), "查询范围外的，按编号单独核对")

    def test_failed_query_leaves_completion_unverified(self):
        iid = self.moved()
        self.tick()
        os.environ["FAKE_CHAOXI_FAIL"] = "1"
        self.scan()
        self.assertIn("未核实", self.row(iid)["you"] or "")

    def test_unverified_occurrence_cannot_be_closed_by_a_previous_suggestion(self):
        import app, settle
        iid = self.moved()
        self.chaoxi([])
        self.scan()
        xlys.write_json(self.data / "duty-notes.json", {"generated": xlys.iso(),
            "advance": {iid: {"did": "已备好材料", "you": "点完成就行。"}}})
        self.assertEqual(settle.plan(), [])
        self.assertIn("未核实", self.row(iid)["you"])
        self.assertNotIn("点完成", self.row(iid)["you"])
        self.assertIn("未核实", app.build_view()["D"]["items"][0]["dueNote"])

    def test_old_links_cannot_close_another_date_or_an_undone_auto_settlement(self):
        import app
        iid = self.moved()
        led, st = self.ledger(), self.state()
        link = {"item_id": "OLD1", "date": "2026-11-10", "occurrence_id": "OLD1:2026-11-10",
                "completed": True, "repeat_rule": "none"}
        led["links"]["cx:OLD1"] = link
        it = led["items"][iid]
        self.assertTrue(app.is_done(it, st, led)[0])
        for changes in ({"item_id": "OLD2", "occurrence_id": "OLD2:2026-11-10"},
                        {"date": "2026-11-09", "occurrence_id": "OLD1:2026-11-09"},
                        {"occurrence_id": "OLD2:2026-11-10"}, {"repeat_rule": "daily"}):
            led["links"]["cx:OLD1"] = {**link, **changes}
            self.assertFalse(app.is_done(it, st, led)[0])
        st["kept"][iid] = {"at": self.NOW, "evidence": "撤销了自动了结"}
        led["links"]["cx:OLD1"] = {**link, "observed_at": xlys.iso()}
        self.assertFalse(app.is_done(it, st, led)[0])
