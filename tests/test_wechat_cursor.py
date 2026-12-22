"""只用合成候选和临时账本检查微信补读的起点，不触发扫描。"""
import contextlib
import io
import json
from unittest.mock import patch

from helpers import Env
import merge
import xlys


class WechatCursorTests(Env):
    NOW = "2026-12-14T00:30:00+08:00"
    OLD = "2026-12-09T07:32:00+08:00"
    NEW = "2026-12-13T08:10:21+08:00"

    def apply(self, rows, updates, old=None):
        led = merge.blank_ledger()
        led["wechat_cursor"] = {"甲群": self.OLD} if old is None else dict(old)
        doc = dict(generated=self.NOW, items=[], scans=rows, wechat_cursor=updates)
        merge.merge_file(led, doc, {})
        return led["wechat_cursor"]

    def test_failed_scan_keeps_progress_and_records_failure(self):
        self.cand_file("1.json", [], wechat_cursor={"甲群": self.OLD},
                       scans=[{"source": "wechat", "state": "ok", "read": 0}])
        self.cand_file("2.json", [], wechat_cursor={"甲群": self.NEW, "乙群": self.NEW},
                       scans=[{"source": "wechat", "state": "fail", "read": "0 条",
                               "finished": self.NEW, "note": "wechat_health: PermissionError"}])
        with patch.object(merge, "halt_check"), patch("writeback.run", return_value=[]):
            self.merge()
        self.assertEqual(self.ledger()["wechat_cursor"], {"甲群": self.OLD})
        self.assertEqual(xlys.read_jsonl(self.data / "scanlog.jsonl")[-1]["state"], "fail")
        self.cand_file("3.json", [], wechat_cursor={"甲群": self.NEW},
                       scans=[{"source": "wechat", "state": "ok", "finished": self.NEW}])
        self.cand_file("4.json", [], wechat_cursor={"甲群": self.OLD},
                       scans=[{"source": "wechat", "state": "ok", "finished": self.OLD}])
        with patch.object(merge, "halt_check"), patch("writeback.run", return_value=[]):
            self.merge()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(merge.main(["--show-cursor"]), 0)
        self.assertEqual(json.loads(out.getvalue()), {"甲群": self.NEW})

    def test_no_coverage_or_mixed_failure_does_not_move_the_window(self):
        ok = {"source": "wechat", "state": "ok"}
        for rows in ([], [{"source": "minutes", "state": "ok"}], [dict(ok, state="off")],
                     [dict(ok, state="warn")], [dict(ok, state="fail"), ok],
                     [dict(ok, coverage="partial_missing_key")], [dict(ok, missing_key_shards=[1])],
                     [dict(ok, coverage={"complete": False})], [dict(ok, coverage={"has_more": True})],
                     [dict(ok, note="PermissionError: Operation not permitted")],
                     [dict(ok, coverage={"status": "partial_missing_key"})],
                     [dict(ok, finished="2026-12-13")], [dict(ok, halted=True)],
                     [dict(ok, finished="2026-12-14T00:31:00+08:00")]):
            with self.subTest(rows=rows):
                self.assertEqual(self.apply(rows, {"甲群": self.NEW}), {"甲群": self.OLD})

    def test_only_newer_valid_points_move_and_other_groups_stay_unchanged(self):
        old = {"甲群": self.OLD, "乙群": self.OLD, "丙群": self.OLD}
        changes = {"甲群": "2026-12-09T00:32:00+02:00", "乙群": self.NEW, "新群": "2026-12-13 07:45",
                   "过晚": "2026-12-13T08:10:22+08:00", "未来": "2026-12-15T02:00:00+08:00",
                   "缺时间": "2026-12-13", "无效": {"at": self.NEW}, "": self.NEW}
        rows = [{"source": "minutes", "state": "fail"},
                {"source": "wechat", "state": "ok", "read": "0 条", "finished": self.NEW}]
        self.assertEqual(self.apply(rows, changes, old),
                         {**old, "乙群": self.NEW, "新群": "2026-12-13 07:45"})

    def test_compare_instants_not_text_and_allow_valid_recovery(self):
        rows = [{"source": "wechat", "state": "ok", "coverage": "complete"}]
        self.assertEqual(self.apply(rows, {"甲群": "2026-12-09T06:00:00Z"}), {"甲群": "2026-12-09T06:00:00Z"})
        self.assertEqual(self.apply(rows, {"甲群": self.NEW}, {"甲群": "无效"}), {"甲群": self.NEW})

