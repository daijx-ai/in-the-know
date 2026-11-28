"""测试公共件：临时数据目录 + fake 朝夕 / fake lark-cli。全部是合成数据。"""
import json, os, sys, tempfile, shutil, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
FAKES = Path(__file__).resolve().parent / "fakes"

class Env(unittest.TestCase):
    NOW = "2026-11-09T09:00:00+08:00"
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="xlys-test-"))
        self.data = self.tmp / "data"; self.data.mkdir()
        self.school = self.tmp / "school"; self.school.mkdir()
        self.cx_state = self.tmp / "chaoxi.json"
        self.lark_data = self.tmp / "lark" / "data.json"; self.lark_data.parent.mkdir()
        self._env = {k: os.environ.get(k) for k in ("XLYS_DATA_DIR", "XLYS_NOW", "FAKE_CHAOXI_STATE", "FAKE_LARK_DATA", "FAKE_CHAOXI_FAIL", "FAKE_LARK_FAIL")}
        os.environ.update(XLYS_DATA_DIR=str(self.data), XLYS_NOW=self.NOW, FAKE_CHAOXI_STATE=str(self.cx_state), FAKE_LARK_DATA=str(self.lark_data))
        os.environ.pop("FAKE_CHAOXI_FAIL", None); os.environ.pop("FAKE_LARK_FAIL", None)
        self.write_config()
        self.lark([])
        self.chaoxi([])
    def tearDown(self):
        for k, v in self._env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)
    def write_config(self, **over):
        cfg = {"chaoxi_bin": str(FAKES / "fake_chaoxi.py"), "lark_cli": str(FAKES / "fake_lark.py"),
               "school_dirs": [str(self.school)], "auto_refresh_minutes": 0, "automation_id": None,
               "whereabouts": {"value": "学校", "since": "2026-11-07", "basis": "合成：返校"},
               # 公开版默认只开朝夕；测试把原来的几个来源和合成的个人设置显式打开。
               "sources": {"chaoxi": True, "minutes": True, "files": True, "wechat": True},
               "lark_account": "personal", "me_names": ["小明", "说话人1"],
               "routine_conflicts": {"学校": ["上班打卡", "下班打卡"]},
               "dom_hints": [["学校", "实验|考|课|论文|作业|老师|助教|学号|班|学生证|三好|运筹"],
                             ["实习", "实习|报销|发票|周报|会议"],
                             ["AI", "AI|Claude|Codex|agent|模型|GPT"], ["学习", "视频|学习|课程|读书"]]}
        cfg.update(over)
        (self.data / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
    def lark(self, minutes):
        self.lark_data.write_text(json.dumps({"minutes": minutes}, ensure_ascii=False))
    def chaoxi(self, items):
        self.cx_state.write_text(json.dumps({"items": items, "processed": [], "calls": []}, ensure_ascii=False))
    def cx(self):
        return json.loads(self.cx_state.read_text())
    def cand_file(self, name, items, **extra):
        d = self.data / "candidates"; d.mkdir(exist_ok=True)
        (d / name).write_text(json.dumps({"generated": self.NOW, "by": "ai", "items": items, **extra}, ensure_ascii=False))
    def merge(self):
        import merge; merge.main([])
    def ledger(self):
        return json.loads((self.data / "ledger.json").read_text())
