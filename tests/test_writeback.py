"""只用临时总账和虚构事项卡，覆盖清点中断、目录缺失和承诺改期。"""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from helpers import Env
import writeback
import xlys


class WritebackRecoveryTests(Env):
    def setUp(self):
        super().setUp()
        self.cards = self.tmp / "cards"
        self.log = self.cards / "工作/回访/动态.md"
        self.other = self.cards / "工作/送审/动态.md"
        for log in (self.log, self.other):
            log.parent.mkdir(parents=True)
            log.write_text("# 原始记录\n", encoding="utf-8")
        self.memo = self.data / "writeback.json"
        self.ledger_path = self.data / "ledger.json"
        self.route({"工作/回访": ["回访"], "工作/送审": ["送审"]})
        self.item = {"id": "m1", "source": "minutes", "source_ref": "合成会议·第一项",
                     "title": "回访进展", "first_seen": self.NOW, "whose": "mine"}
        self.store(self.item)

    def route(self, keywords):
        self.write_config(assistant={"writeback": True, "cards_root": str(self.cards),
                                     "card_keywords": keywords})

    def store(self, *items):
        self.ledger_path.write_text(json.dumps({"items": {it["id"]: it for it in items}}),
                                    encoding="utf-8")

    def test_missing_then_restored(self):
        self.log.unlink()
        self.assertEqual(writeback.run(), [])
        self.assertFalse(self.log.exists())
        self.assertNotIn("m1:new", json.loads(self.memo.read_text())["seen"])
        os.environ["XLYS_NOW"] = "2026-11-11T13:00:00+08:00"
        self.log.write_text("# 已恢复", encoding="utf-8")
        self.assertEqual(len(writeback.run()), 1)
        self.assertEqual(writeback.run(), [])
        self.assertEqual(self.log.read_text().count("新进一条"), 1)

    def test_interrupted_after_append_without_receipt(self):
        before = self.ledger_path.read_bytes()
        with mock.patch.object(xlys, "write_json", side_effect=OSError("无法保存回执")):
            with self.assertRaisesRegex(OSError, "无法保存回执"):
                writeback.run()
        self.assertEqual(self.log.read_text().count("新进一条"), 1)
        os.environ["XLYS_NOW"] = "2026-11-10T08:00:00+08:00"
        self.assertEqual(writeback.run(), [])
        self.assertIn("m1:new", json.loads(self.memo.read_text())["seen"])
        self.assertEqual(self.log.read_text().count("新进一条"), 1)
        self.assertEqual(self.ledger_path.read_bytes(), before)

    def test_ambiguous_routing_waits_for_a_unique_match(self):
        self.item.update(quote="送审")
        self.store(self.item)
        self.assertEqual(writeback.run(), [])
        self.route({"工作/送审": ["回访"]})
        self.assertEqual(len(writeback.run()), 1)
        self.assertNotIn("清点", self.log.read_text())
        self.assertIn("回访进展", self.other.read_text())

    def test_conflicting_card_refs_do_not_pick_first(self):
        refs = [{"source": "assistant", "source_ref": f"事项卡·工作/{name}·k"}
                for name in ("回访", "送审")]
        self.item.update(refs=refs, history=[{"field": "change", "new": "交付", "at": self.NOW}])
        self.store(self.item)
        self.assertEqual(writeback.run(), [])
        self.item.update(refs=refs[1:])
        self.store(self.item)
        self.assertEqual(len(writeback.run()), 1)
        self.assertIn("交付", self.other.read_text())
        self.assertNotIn("清点", self.log.read_text())

    def test_symlink_to_another_card_is_not_a_match(self):
        self.log.unlink()
        self.log.symlink_to(self.other)
        self.assertEqual(writeback.run(), [])
        self.assertNotIn("清点", self.other.read_text())

    def test_unconfirmed_owner_with_deadline_waits_for_acceptance(self):
        self.item.update(whose="others", due="2026-11-11")
        self.store(self.item)
        self.assertEqual(writeback.run(), [])
        xlys.write_json(self.data / "state.json", {"accepted": {"m1": self.NOW}})
        self.assertEqual(len(writeback.run()), 1)
        self.assertEqual(writeback.run(), [])

    def test_new_route_logs_only_the_new_change(self):
        self.assertEqual(len(writeback.run()), 1)
        self.route({"工作/送审": ["回访"]})
        self.item["history"] = [{"field": "change", "new": "补充附件", "at": self.NOW}]
        self.store(self.item)
        self.assertEqual(len(writeback.run()), 1)
        self.assertNotIn("新进一条", self.other.read_text())
        self.assertIn("补充附件", self.other.read_text())
        self.assertNotIn("补充附件", self.log.read_text())
        self.assertEqual(writeback.run(), [])

    def test_concurrent_refresh_writes_once(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: writeback.run(), range(2)))
        self.assertEqual(sum(map(len, results)), 1)
        self.assertEqual(self.log.read_text().count("新进一条"), 1)

    def test_unreadable_receipt_does_not_replay_history(self):
        self.memo.write_text('{"seen":', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "回执"):
            writeback.run()
        self.assertEqual(self.memo.read_text(), '{"seen":')
        self.assertNotIn("清点", self.log.read_text())

    def test_two_commitments_with_same_text_and_rescheduling_back_and_forth(self):
        self.store(self.item, dict(self.item, id="m2", source_ref="合成会议·第二项"))
        self.assertEqual(len(writeback.run()), 2)
        self.assertEqual(self.log.read_text().count("新进一条"), 2)
        self.item["history"] = []
        for i, (a, b) in enumerate([(10, 11), (11, 10), (10, 11)]):
            self.item["history"].append({"field": "due", "old": f"2026-11-{a}", "new": f"2026-11-{b}",
                                         "at": f"2026-11-09T09:0{i}:00+08:00"})
            self.store(self.item)
            self.assertEqual(len(writeback.run()), 1)
            self.assertEqual(writeback.run(), [])
        self.assertEqual(self.log.read_text().count("从 11/10 改到 11/11"), 2)

    def test_existing_receipts_are_not_replayed(self):
        self.item["history"] = [
            {"field": "due", "old": f"2026-11-{a}", "new": f"2026-11-{b}", "at": self.NOW}
            for a, b in [(10, 11), (11, 10), (10, 11)]]
        self.store(self.item)
        xlys.write_json(self.memo, {"since": "2026-11-08T00:00:00+08:00", "updated": self.NOW,
                                    "seen": ["m1:new", "m1:due:2026-11-10", "m1:due:2026-11-11"]})
        self.assertEqual(writeback.run(), [])
        self.assertEqual(writeback.run(), [])
        self.assertEqual(self.log.read_text(), "# 原始记录\n")
