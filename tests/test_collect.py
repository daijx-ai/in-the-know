import json, os, time
from pathlib import Path
from helpers import Env
import collect, xlys

MIN = [{"token": "tokA", "title": "合成会议甲", "start": "2026.11.08 20:00:00",
        "todos": ["@说话人1 写周报：整理本周进展", "@张三 做海报：周三前", "整理相关资料内容"]},
       {"token": "tokB", "title": "合成会议乙", "start": "2026.11.09 08:00:00", "todos": []}]

class CollectTests(Env):
    def setUp(self):
        super().setUp()
        self.lark(MIN)
        self.chaoxi([
            {"id": "R1", "title": "上班打卡", "date": "2026-11-02", "time": "09:00", "repeat_rule": "weekly"},
            {"id": "C1", "title": "报名校园创新赛", "date": None},
            {"id": "C2", "title": "整理 Claude 账号", "date": None, "completed": True},
            {"id": "C3", "title": "我们排的", "date": None, "capture_request_id": "xlys-Kabc-1"},
        ])
        (self.school / "实验报告2-方差分析-待字段确认.docx").write_text("x")
        (self.school / "实验报告1-客户数据分析-待核对.docx").write_text("x")
        (self.school / "旧资料.zip").write_text("x")
        os.utime(self.school / "旧资料.zip", (time.time() - 10 * 86400,) * 2)

    def rows(self):
        return xlys.read_jsonl(self.data / "scanlog.jsonl")

    def test_all_sources_ok(self):
        collect.main([])
        rows = {r["source"]: r for r in self.rows()}
        self.assertEqual({k: rows[k]["state"] for k in rows}, {"chaoxi": "ok", "minutes": "ok", "files": "ok", "xxt": "off"})
        self.assertEqual(rows["chaoxi"]["found"], 1, "只算没完成的清单；我们自己排进去的不重复算")
        self.assertEqual(rows["minutes"]["found"], 3)
        self.assertEqual(rows["files"]["found"], 2)
        cand = json.loads(next((self.data / "candidates").glob("*-collect.json")).read_text())
        by = {c["source_ref"]: c for c in cand["items"]}
        self.assertEqual(by["tokA·合成会议甲·1"]["whose"], "others")
        self.assertEqual(by["tokA·合成会议甲·0"]["whose"], "unsure")
        self.assertIn("xlys-Kabc-1", cand["links"])
        self.assertTrue(any(c["title"].startswith("「实验报告2-方差分析」") for c in cand["items"]))
        self.assertTrue((self.data / "raw" / "chaoxi").is_dir() and (self.data / "raw" / "minutes" / "latest.json").exists())
        q = [c for c in self.cx()["calls"] if c["mode"] == "--query"]
        self.assertEqual(q[0]["req"], {"from": "2026-11-06", "to": "2026-11-15"})  # 往前 3 天收没勾的
        self.assertFalse(any(c["mode"] != "--query" for c in self.cx()["calls"]), "采集对朝夕只读")

    def test_minutes_detail_cached(self):
        collect.main(["--only", "minutes"]); collect.main(["--only", "minutes"])
        calls = [json.loads(l) for l in (self.lark_data.parent / "calls.jsonl").read_text().splitlines()]
        details = [c for c in calls if c[1] == "+detail"]
        # tokA 有 todo → 只拉一次；tokB 刚上传且没有 todo → 48h 内每次再拉
        self.assertEqual(sum("tokA" in c[c.index("--minute-tokens") + 1] for c in details), 1)
        self.assertEqual(sum("tokB" in c[c.index("--minute-tokens") + 1] for c in details), 2)
        self.assertTrue(all(c[c.index("--as") + 1] == "user" and c[c.index("--account") + 1] == "personal" for c in calls))

    def test_failures_written_not_reused(self):
        collect.main([])
        os.environ["FAKE_LARK_FAIL"] = "1"; os.environ["FAKE_CHAOXI_FAIL"] = "1"
        self.write_config(school_dirs=[str(self.tmp / "nope")])
        collect.main([])
        last = {}
        for r in self.rows(): last[r["source"]] = r
        self.assertEqual({k: last[k]["state"] for k in ("chaoxi", "minutes", "files")}, {"chaoxi": "fail", "minutes": "fail", "files": "fail"})
        self.assertIn("授权过期", last["minutes"]["note"])
        st = {s["id"]: s for s in xlys.source_status(self.rows(), xlys.load_config())}
        self.assertEqual(st["minutes"]["found"], 0); self.assertIn("不再显示", st["minutes"]["note"])

if __name__ == "__main__":
    import unittest; unittest.main()
