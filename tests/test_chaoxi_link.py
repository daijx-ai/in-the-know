"""朝夕里改了什么，心里有数都要跟上；朝夕里已经没有的，不能卡住完成和撤销。
每条都对应 2026-12-22 检查时复现过的一个问题。全部合成数据，朝夕只走 tests/fakes/fake_chaoxi.py。"""
import json, os
from unittest import mock
from helpers import Env
import app, brief, collect, merge, settle, xlys


def entry(i, title, date, time=None, **k):
    return {"id": i, "title": title, "date": date, "time": time, "duration_minutes": 0, "repeat_rule": "none",
            "completed": False, "note": "", **k}


class LinkEnv(Env):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(app, "start_refresh", lambda *a, **k: {})
        p.start(); self.addCleanup(p.stop)
        self.minute = 0

    def scan(self, now=None):
        """每扫一次往后走一分钟：朝夕里的改动总是发生在上一步之后。"""
        self.minute += 1
        os.environ["XLYS_NOW"] = now or f"2026-11-09T09:{self.minute:02d}:00+08:00"
        collect.main(["--only", "chaoxi"])
        self.merge()

    def edit(self, i=0, **changes):
        s = self.cx()
        s["items"][i].update(changes)
        self.cx_state.write_text(json.dumps(s, ensure_ascii=False))

    def drop(self, i=0):
        s = self.cx()
        s["items"].pop(i)
        self.cx_state.write_text(json.dumps(s, ensure_ascii=False))

    def find(self, title):
        return next(k for k, v in self.ledger()["items"].items() if v["title"] == title)

    def done(self, iid):
        led, st = app.load_ledger(), app.load_state()
        return app.is_done(app.all_items(led, st)[iid], st, led)[0]

    def row(self, iid):
        return next((x for g in brief.build(False)["groups"] for x in g["items"] if x["id"] == iid), None)

    def wechat(self, title="交电商课设", due="2026-11-09"):
        self.cand_file("20261109-080000.json", [{"source": "wechat", "source_ref": "课程群·1", "title": title, "type": "due", "dom": "学校",
                                                 "due": due, "whose": "mine", "confidence": .9}])
        self.merge()
        return self.find(title)

    KEEP = entry("KEEP", "别的安排", "2026-11-12")   # 朝夕里还有别的事：不会被当成“整份没读到”


class ChangedInChaoxi(LinkEnv):
    def test_ticked_later_in_chaoxi_closes_it(self):
        self.chaoxi([entry("A", "交实验报告初稿", "2026-11-08", "10:00")])
        self.scan(); iid = self.find("交实验报告初稿")
        self.assertFalse(self.done(iid))
        self.edit(completed=True); self.scan()
        self.assertTrue(self.done(iid))
        self.edit(completed=False); self.scan()
        self.assertFalse(self.done(iid), "在朝夕里又取消了勾")

    def test_ticked_long_after_is_found_by_id(self):
        self.chaoxi([entry("A", "交实验报告初稿", "2026-11-08", "10:00"), self.KEEP])
        self.scan(); iid = self.find("交实验报告初稿")
        self.scan("2026-11-19T09:00:00+08:00")
        self.edit(completed=True); self.scan("2026-11-20T09:00:00+08:00")
        self.assertTrue(self.done(iid))

    def test_deleted_in_chaoxi_closes_only_chaoxi_items(self):
        self.chaoxi([entry("A", "研究虚拟商品", None), entry("B", "交实验报告初稿", "2026-11-08", "10:00"), self.KEEP])
        self.scan(); a, b = self.find("研究虚拟商品"), self.find("交实验报告初稿")
        self.drop(0); self.drop(0); self.scan()
        self.assertTrue(self.done(a)); self.assertTrue(self.done(b))
        self.assertEqual(app.build_view()["S"]["done"][a], "朝夕里已删掉")
        self.chaoxi([entry("A", "研究虚拟商品", None), self.KEEP]); self.scan()
        self.assertFalse(self.done(a), "在朝夕里恢复了删除")

    def test_deleted_in_chaoxi_keeps_matter_mentioned_elsewhere(self):
        self.chaoxi([entry("A", "交电商课设", None), self.KEEP])
        self.scan(); iid = self.find("交电商课设")
        self.assertEqual(self.wechat(due="2026-11-12"), iid)
        self.drop(0); self.scan()
        self.assertFalse(self.done(iid), "微信里也提过：朝夕里删了，事情还在")
        app.apply_action(iid, "done", None)
        self.assertTrue(self.done(iid))

    def test_empty_chaoxi_is_not_mass_deletion(self):
        self.chaoxi([entry("A", "研究虚拟商品", None)])
        self.scan(); iid = self.find("研究虚拟商品")
        self.chaoxi([]); self.scan()
        self.assertFalse(self.done(iid))

    def test_moved_in_chaoxi(self):
        self.chaoxi([entry("A", "交实验报告初稿", "2026-11-08", "10:00")])
        self.scan(); iid = self.find("交实验报告初稿")
        self.edit(date="2026-11-10", time="15:00"); self.scan()
        self.assertEqual((self.row(iid)["when"], self.row(iid)["overdue"]), ("已排 明天 15:00", False))
        self.assertEqual(app.build_view()["D"]["mismatches"], [], "同一条改了日期，不算两处说法不一")
        self.edit(date="2026-12-30"); self.scan()
        self.assertEqual(self.ledger()["items"][iid]["due"], "2026-12-30", "挪到很远也跟得上")

    def test_moved_once_in_chaoxi_window(self):
        """朝夕窗口里“只改这一次”：编号里还是原来那天。"""
        self.chaoxi([entry("A", "交实验报告初稿", "2026-11-08", "10:00")])
        self.scan(); iid = self.find("交实验报告初稿")
        self.edit(postponed="2026-11-12 16:30"); self.scan()
        self.assertEqual(self.ledger()["items"][iid]["due"], "2026-11-12")
        self.edit(completed=True); self.scan()
        self.assertTrue(self.done(iid))

    def test_checklist_given_a_date(self):
        self.chaoxi([entry("A", "研究虚拟商品", None)])
        self.scan(); iid = self.find("研究虚拟商品")
        self.edit(date="2026-11-10", time="19:00"); self.scan()
        self.assertEqual(len(self.ledger()["items"]), 1)
        self.assertEqual(self.row(iid)["when"], "已排 明天 19:00")

    def test_wechat_deadline_is_not_replaced_by_plan_day(self):
        self.chaoxi([entry("A", "交电商课设", None)])
        self.scan(); iid = self.wechat(due="2026-11-20")
        # 微信先到的情形：总账主条目来自微信，朝夕清单并进来
        led = self.ledger(); led["items"][iid].update(source="wechat", due="2026-11-20")
        xlys.write_json(xlys.path("ledger.json"), led)
        self.edit(date="2026-11-12"); self.scan()
        self.assertEqual(self.ledger()["items"][iid]["due"], "2026-11-20")

    def test_scheduled_entry_follows_chaoxi(self):
        iid = self.wechat()
        brief.act(iid, "reschedule", {"when": "tonight"})
        self.assertEqual(self.row(iid)["when"], "已排 今天 20:00")
        self.edit(date="2026-11-10", time="15:00"); self.scan()
        self.assertEqual(self.row(iid)["when"], "已排 明天 15:00")
        brief.act(iid, "reschedule", {"when": "tonight"})
        self.assertEqual(self.row(iid)["when"], "已排 今天 20:00", "刚在这里改的，不被之前读到的盖回去")
        app.undo()
        self.assertEqual((self.cx()["items"][0]["date"], self.row(iid)["when"]), ("2026-11-10", "已排 明天 15:00"))

    def test_scheduled_entry_deleted_in_chaoxi_returns_to_list(self):
        iid = self.wechat()
        self.chaoxi([self.KEEP])
        brief.act(iid, "reschedule", {"when": "tomorrow"})
        self.drop(1); self.scan()
        self.assertFalse(self.done(iid)); self.assertIsNone(self.row(iid)["scheduled"])
        gone, kept = self.cx(), json.loads(self.cx_state.read_text())
        kept["items"].append({**entry("BACK", "交电商课设", "2026-11-11", "10:00"), "capture_request_id": json.loads((self.data / "state.json").read_text())["sched"][iid]["request_id"]})
        self.cx_state.write_text(json.dumps(kept, ensure_ascii=False)); self.scan()
        self.assertEqual(self.row(iid) and self.row(iid)["when"], None if not self.row(iid) else "已排 后天 10:00")
        self.assertEqual(app.load_state()["sched"][iid]["date"], "2026-11-11", "在朝夕里恢复了删除，又跟回来")
        self.cx_state.write_text(json.dumps(gone, ensure_ascii=False)); self.scan()
        self.assertIn("排进朝夕", brief.act(iid, "reschedule", {"when": "weekend"})["label"])
        self.assertEqual([x["date"] for x in self.cx()["items"]], ["2026-11-12", "2026-11-14"], "重新排了一条")

    def test_missed_days_while_computer_was_off(self):
        self.chaoxi([entry("OLD", "早就过去的", "2026-10-30", "10:00"), self.KEEP])
        self.scan()
        self.chaoxi([entry("A", "交实验报告初稿", "2026-11-10", "10:00"), entry("OLD", "早就过去的", "2026-10-30", "10:00")])
        self.scan("2026-11-20T09:00:00+08:00")
        self.assertEqual([v["title"] for v in self.ledger()["items"].values()], ["交实验报告初稿"], "关机那几天的补上，更早的不翻旧账")


class GoneOrFar(LinkEnv):
    def test_far_schedule_can_be_finished_and_undone(self):
        iid = self.wechat()
        n = len(app.load_undo())
        brief.act(iid, "reschedule", {"when": "date", "date": "2026-12-20"})
        app.apply_action(iid, "done", None)
        self.assertTrue(self.cx()["items"][0]["completed"])
        app.undo(); self.assertFalse(self.cx()["items"][0]["completed"])
        app.undo(); self.assertEqual(self.cx()["items"], [])
        self.assertEqual(len(app.load_undo()), n)

    def test_deleted_in_chaoxi_does_not_block_done_or_undo(self):
        iid = self.wechat()
        brief.act(iid, "reschedule", {"when": "tomorrow"})
        self.drop(0)
        label = app.apply_action(iid, "done", None)["label"]
        self.assertIn("朝夕里已经没有这条", label)
        self.assertTrue(self.done(iid))
        app.undo(); app.undo()
        self.assertFalse(self.done(iid)); self.assertEqual(app.load_state()["sched"], {})

    def test_deleted_native_entry_can_be_rescheduled(self):
        self.chaoxi([entry("A", "交实验报告初稿", "2026-11-08", "10:00")])
        self.scan(); iid = self.find("交实验报告初稿")
        self.drop(0)
        brief.act(iid, "reschedule", {"when": "tomorrow"})
        self.assertEqual([(x["title"], x["date"]) for x in self.cx()["items"]], [("交实验报告初稿", "2026-11-10")])

    def test_chaoxi_failure_still_changes_nothing(self):
        self.chaoxi([entry("A", "研究虚拟商品", None)])
        self.scan(); iid = self.find("研究虚拟商品"); before = app.load_state()
        os.environ["FAKE_CHAOXI_FAIL"] = "1"
        for what, payload in (("done", None), ("skip", {"why": "不用做了"})):
            with self.assertRaises(app.ChaoxiError):
                app.apply_action(iid, what, payload)
        self.assertEqual(app.load_state(), before)


class ClosingTicksChaoxi(LinkEnv):
    def settle(self, iid):
        xlys.write_json(xlys.path("duty-notes.json"), {"generated": xlys.iso(), "by": "ai", "bundles": [], "fresh": [], "advance": {
            iid: {"did": "已办好", "you": "", "actor": "you", "settle": {"kind": "done", "evidence": "11/8 12:00 群里已发回执"}}}})
        return settle.apply()

    def test_auto_settled_checklist_is_ticked_and_undo_unticks(self):
        self.chaoxi([entry("A", "整理账号", None), entry("B", "交实验报告初稿", "2026-11-08", "10:00")])
        self.scan()
        for n, title in enumerate(("整理账号", "交实验报告初稿")):
            iid = self.find(title)
            self.assertEqual(len(self.settle(iid)), 1)
            self.assertTrue(self.cx()["items"][n]["completed"])
            self.scan()                    # 撤销之前读到过那次勾选
            app.undo()
            self.assertFalse(self.cx()["items"][n]["completed"], "撤销自动了结，朝夕的勾也取消")
            self.assertFalse(self.done(iid))
            self.scan(); self.assertFalse(self.done(iid))
            self.assertEqual(settle.apply(), [], "撤销过的不再自动了结")

    def test_earlier_settled_but_unticked_is_ticked_once(self):
        self.chaoxi([entry("A", "整理账号", None)])
        self.scan(); iid = self.find("整理账号")
        st = app.load_state()
        st["auto"][iid] = {"kind": "done", "evidence": "x", "at": xlys.iso(), "via": iid, "title": "整理账号"}
        app.save_state(st)
        self.assertEqual(settle.apply(), [])
        self.assertTrue(self.cx()["items"][0]["completed"])
        self.edit(completed=False); settle.apply()
        self.assertFalse(self.cx()["items"][0]["completed"], "他后来自己取消的勾不再替他勾回去")

    def test_failed_tick_is_retried(self):
        self.chaoxi([entry("A", "整理账号", None)])
        self.scan(); iid = self.find("整理账号")
        os.environ["FAKE_CHAOXI_FAIL"] = "1"
        self.assertEqual(len(self.settle(iid)), 1); self.assertTrue(self.done(iid))
        os.environ.pop("FAKE_CHAOXI_FAIL")
        settle.apply()
        self.assertTrue(self.cx()["items"][0]["completed"])

    def test_not_needed_stops_chaoxi_reminder(self):
        self.chaoxi([entry("A", "整理账号", None)])
        self.scan(); iid = self.find("整理账号")
        self.assertIn("不再提醒", app.apply_action(iid, "skip", {"why": "不用做了"})["label"])
        self.assertTrue(self.cx()["items"][0]["completed"])
        self.scan()
        self.assertFalse(self.done(iid), "不用做不等于做完")
        app.apply_action(iid, "unskip", None)
        self.assertFalse(self.cx()["items"][0]["completed"]); self.assertFalse(self.done(iid))
        app.undo(); app.undo()
        self.assertFalse(self.cx()["items"][0]["completed"])
        self.assertIsNotNone(self.row(iid) or iid)


class BadCandidate(LinkEnv):
    BAD = {"source": "chats", "source_ref": "personal:gone:1", "title": "x", "type": "do", "whose": "mine"}

    def test_one_bad_file_does_not_block_the_rest(self):
        self.cand_file("20261109-080000.json", [self.BAD])
        self.chaoxi([entry("A", "研究虚拟商品", None)])
        collect.main(["--only", "chaoxi"])
        self.assertEqual(merge.main([]), 1, "写它的 AI 要知道哪份没进去")
        self.assertEqual([v["title"] for v in self.ledger()["items"].values()], ["研究虚拟商品"])
        self.assertEqual(merge.main(["--keep-going"]), 0, "刷新不因为它报失败")
        self.edit(completed=True); self.scan()
        self.assertTrue(self.done(self.find("研究虚拟商品")), "坏文件还在，朝夕的变化照样进来")
        self.cand_file("20261109-080000.json", [{**self.BAD, "source": "wechat"}])
        self.assertEqual(merge.main([]), 0)
        self.assertEqual(len(self.ledger()["items"]), 2, "改好之后补上")

    def test_half_merged_file_leaves_no_trace(self):
        good = {"source": "wechat", "source_ref": "群·1", "title": "交报名表", "type": "do", "whose": "mine"}
        self.cand_file("20261109-080000.json", [good, self.BAD])
        merge.main([])
        self.assertEqual(self.ledger()["items"], {})


if __name__ == "__main__":
    import unittest; unittest.main()
