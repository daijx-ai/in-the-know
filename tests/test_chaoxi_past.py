"""朝夕前几天没勾的一次性日程：第二天收进心里有数；替他结掉时朝夕那条也勾上；点完成也能勾上。全部合成数据。"""
import json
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
