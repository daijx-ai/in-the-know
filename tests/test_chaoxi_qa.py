"""真实朝夕二进制 · 只在 --qa --data-dir 隔离目录里写。正式朝夕数据不做任何写入测试。
需要：XLYS_QA_DIR=<绝对路径>，并且该目录的 QA 朝夕实例在运行（朝夕的 GUI 单实例锁是全局的，
正式朝夕运行时 QA 实例起不来）。没设就跳过。"""
import json, os, unittest, datetime as dt
from helpers import Env
import app, collect, merge, xlys

QA = os.environ.get("XLYS_QA_DIR")
BIN = os.environ.get("XLYS_CHAOXI_BIN") or xlys.find_chaoxi()

@unittest.skipUnless(QA, "未设置 XLYS_QA_DIR")
class ChaoxiQATests(Env):
    NOW = None
    def setUp(self):
        super().setUp()
        os.environ.pop("XLYS_NOW", None)
        assert "Application Support/Chaoxi" not in QA and os.path.isabs(QA)
        self.write_config(chaoxi_bin=BIN, chaoxi_args=["--qa", "--data-dir", QA])
        self.cfg = xlys.load_config()
        self.today = xlys.now().date().isoformat()
        self.tag = xlys.stamp()

    def q(self, title):
        r = app.chaoxi_query(self.today, (xlys.now().date() + dt.timedelta(days=10)).isoformat(), self.cfg)
        out = [c for c in r["checklist"] if c["title"] == title]
        for d in r["days"]:
            out += [s for s in d["schedule"] if s["title"] == title]
        return out

    def test_capture_complete_reopen_reschedule_conflict_pause(self):
        # 1. 用心里有数的“排进朝夕”路径写一条
        self.cand_file("20261109-090000.json", [{"source": "wechat", "source_ref": f"QA·{self.tag}", "title": f"QA 心里有数 {self.tag}",
                                                  "type": "do", "dom": "个人", "whose": "mine", "confidence": 0.9}])
        merge.main([])
        iid = next(iter(self.ledger()["items"]))
        j = app.apply_action(iid, "schedule", {"date": self.today, "time": "21:30", "duration": 30})
        self.assertIn("saved", j["label"])
        rid = json.loads((self.data / "state.json").read_text())["sched"][iid]["request_id"]
        got = self.q(f"QA 心里有数 {self.tag}"); self.assertEqual(len(got), 1); self.assertEqual(got[0]["capture_request_id"], rid)
        # 2. 完成 / 重新打开
        app.apply_action(iid, "done", {}); self.assertTrue(self.q(f"QA 心里有数 {self.tag}")[0]["completed"])
        app.apply_action(iid, "reopen", {}); self.assertFalse(self.q(f"QA 心里有数 {self.tag}")[0]["completed"])
        # 3. 改时间（update + if_match）
        tomorrow = (xlys.now().date() + dt.timedelta(days=1)).isoformat()
        app.apply_action(iid, "schedule", {"date": tomorrow, "time": "20:00", "duration": 60})
        got = self.q(f"QA 心里有数 {self.tag}")[0]; self.assertEqual((got["date"], got["time"]), (tomorrow, "20:00"))
        # 4. 冲突：拿过期 revision 改 → conflict，心里有数报错且不改本地
        stale = {"request_id": f"xlys-qa-{self.tag}-c", "op": "update", "target": {"capture_request_id": rid},
                 "if_match": "r000000000000000000000000", "fields": {"time": "22:00"}, "source": "cli"}
        r = app.chaoxi_run("--change", stale, self.cfg)
        self.assertEqual(r.get("status"), "conflict")
        with self.assertRaises(app.ChaoxiError): app.check_receipt(r, "change")
        # 5. 重复作息 → pause_range（确认后）→ 撤销 resume
        cap = {"request_id": f"xlys-qa-routine-{self.tag}", "title": f"上班打卡 QA{self.tag}", "date": self.today, "time": "09:00", "repeat_rule": "daily", "source": "cli"}
        r = app.chaoxi_run("--capture", cap, self.cfg); app.check_receipt(r, "capture")
        self.write_config(chaoxi_bin=BIN, chaoxi_args=["--qa", "--data-dir", QA], routine_conflicts={"学校": [f"上班打卡 QA{self.tag}"]})
        collect.main(["--only", "chaoxi"])
        mm = [m for m in app.build_view()["D"]["mismatches"] if m["kind"] == "routine"]; self.assertEqual(len(mm), 1)
        app.apply_action(None, "pause", {"id": mm[0]["id"], "confirmed": True})
        self.assertEqual(self.q(f"上班打卡 QA{self.tag}"), [], "暂停范围内不再出现")
        app.undo()
        self.assertTrue(self.q(f"上班打卡 QA{self.tag}"), "撤销后恢复")

if __name__ == "__main__":
    unittest.main()
