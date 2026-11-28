"""duty-notes 检查：缺 actor、settle 无证据、settle 后还让点完成、you 里有路径。"""
import unittest
from helpers import ROOT  # noqa: F401  (把 scripts 加进路径)
import notes_check


class NotesCheck(unittest.TestCase):
    def test_rules(self):
        errs, warns = notes_check.check({"advance": {
            "ok": {"you": "发给班长", "actor": "you"},
            "noactor": {"you": "发给班长"},
            "settled_ok": {"you": "", "settle": {"kind": "done", "evidence": "11/20 14:56 班长回“好”"}},
            "settled_bad": {"you": "点完成就行", "settle": {"kind": "done", "evidence": ""}},
            "path": {"you": "打开 /Users/x/a.pdf 看一眼", "actor": "you"},
            "long": {"you": "字" * 90, "actor": "you"}}})
        joined = "\n".join(errs)
        self.assertIn("noactor：缺 actor", joined)
        self.assertIn("settled_bad：settle 没有证据", joined)
        self.assertIn("settled_bad：已经写了 settle", joined)
        self.assertIn("path：you 里有文件路径", joined)
        self.assertNotIn("ok：", joined); self.assertNotIn("settled_ok：", joined)
        self.assertEqual(len(warns), 1)
