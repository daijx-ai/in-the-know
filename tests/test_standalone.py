"""没装朝夕、只接微信的人也能完整用：不提朝夕、不碰朝夕，做完／不用做／改期／撤销都只记在本机。"""
import unittest
from unittest import mock
from helpers import Env
import app, brief, duty, merge, xlys

ITEMS = [{"source": "wechat", "source_ref": "项目群·11/8 10:00·小王", "quote": "报价单今天给我", "title": "把报价单发给小王", "type": "due",
          "dom": "工作", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "点名"},
         {"source": "wechat", "source_ref": "小李·11/8 11:00·小李", "quote": "晚上回你", "title": "回小李周末去不去", "type": "decide",
          "dom": "个人", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "答应过"}]


class Standalone(Env):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(xlys, "find_chaoxi", return_value=None); p.start(); self.addCleanup(p.stop)
        # 真调到朝夕就当场报错
        q = mock.patch.object(app, "chaoxi_run", side_effect=AssertionError("没装朝夕却去调了")); q.start(); self.addCleanup(q.stop)
        self.write_config(chaoxi_bin=None, sources={"wechat": True}, automation_id="launchd", wechat={"tiers": {"自己读": ["项目群"]}})

    def scan(self, state="ok", at=None, items=ITEMS, **row):
        at = at or self.NOW
        self.n = getattr(self, "n", 0) + 1
        self.cand_file(f"2026110{self.n}-085000.json", items, wechat_cursor={"项目群": at},
                       scans=[{"source": "wechat", "state": state, "finished": at, **row}])
        merge.main([])

    def ids(self):
        return {v["title"]: k for k, v in self.ledger()["items"].items()}

    def test_empty_state_tells_him_to_connect(self):
        self.write_config(chaoxi_bin=None, sources={})
        b = brief.build()
        self.assertEqual(b["setup"]["sources"], [])
        self.assertIn("还没接上任何来源", b["headline"])
        self.assertIn("prompts/setup.md", b["setup"]["prompt"])
        self.assertTrue((xlys.SRC_DIR / "prompts/setup.md").is_file())
        self.assertFalse(b["stale_scan"])

    def test_done_skip_reschedule_undo_stay_local(self):
        self.scan()
        i = self.ids()
        b = brief.build()
        self.assertFalse(b["chaoxi"])
        self.assertEqual(b["setup"]["sources"], ["微信"])
        item = next(x for g in b["groups"] for x in g["items"] if x["id"] == i["回小李周末去不去"])
        self.assertIn("reschedule", item["actions"])
        r = brief.act(i["回小李周末去不去"], "reschedule", {"when": "date", "date": "2026-11-09", "time": "21:00"})
        self.assertNotIn("朝夕", r["label"])
        item = next(x for g in r["groups"] for x in g["items"] if x["id"] == i["回小李周末去不去"])
        self.assertIsNone(item["scheduled"], "没有朝夕，到点提醒得由菜单栏自己发")
        self.assertEqual(item["due"][:16], "2026-11-09T21:00")
        app.undo()
        self.assertEqual(app.load_state()["sched"], {})
        for act in ("done", "skip"):
            brief.act(i["回小李周末去不去"], act)
            self.assertNotIn(i["回小李周末去不去"], [x["id"] for g in brief.build()["groups"] for x in g["items"]])
            app.undo()
        self.assertNotIn("朝夕", str(brief.build()["groups"]))

    def test_work_is_called_work(self):
        self.scan()
        i = self.ids()["把报价单发给小王"]
        self.assertEqual(self.ledger()["items"][i]["dom"], "实习", "总账里还是老名字")
        self.assertEqual(xlys.dom_name("实习", xlys.load_config()), "工作")
        self.assertEqual(app.build_view()["D"]["work_name"], "工作")
        self.assertEqual(next(x["dom"] for g in brief.build()["groups"] for x in g["items"] if x["id"] == i), "工作")
        self.assertEqual(duty.build_duty()["work_name"], "工作")

    def test_refresh_rescans_when_ai_is_the_only_reader(self):
        """只接了微信：↻ 只重读本机来源等于什么都没读，要连扫描一起跑；刚扫过一小时内不重复。"""
        (self.data / "duty-notes.json").write_text('{"generated": "%s", "by": "ai"}' % self.NOW)
        self.scan(at="2026-11-09T07:40:00+08:00")
        self.assertTrue(brief.build()["rescan"])
        self.scan(at="2026-11-09T08:30:00+08:00")
        self.assertFalse(brief.build()["rescan"])

    def test_failed_wechat_says_how_to_retry(self):
        self.scan("fail", note="Permission denied")
        b = brief.build()
        self.assertIn("解决后点菜单栏里的 ↻ 重读", b["stale_note"])
        self.assertTrue(b["rescan"])

    def test_groups_nobody_decided_on_are_shown_until_decided(self):
        self.scan(new_groups=["读书会", "项目群"])
        self.assertEqual(brief.build()["setup"]["new_groups"], ["读书会"], "定过的不再列")
        self.write_config(chaoxi_bin=None, sources={"wechat": True}, automation_id="launchd",
                          wechat={"tiers": {"自己读": ["项目群"]}, "skip_chats": ["读书会"]})
        self.assertEqual(brief.build()["setup"]["new_groups"], [])

    def test_local_schedule_survives_three_bad_days_and_recovery_clears_halt(self):
        for d in (7, 8, 9):
            xlys.append_jsonl(self.data / "scanlog.jsonl", {"source": "wechat", "state": "fail", "finished": f"2026-11-0{d}T08:00:00+08:00"})
        with mock.patch("ai_scan.disable", side_effect=AssertionError("一个来源坏了，不能把每天的扫描整个停掉")):
            merge.main([])
        self.assertEqual(self.ledger().get("halted") or {}, {})
        led = self.ledger(); led["halted"] = {"wechat": {"at": "2026-11-09T08:05:00+08:00", "automation_disabled": True}}
        xlys.write_json(self.data / "ledger.json", led)
        merge.main([])
        self.assertIn("wechat", self.ledger()["halted"], "还没读通，标记留着")
        self.scan()
        self.assertEqual(self.ledger()["halted"], {})


if __name__ == "__main__":
    unittest.main()
