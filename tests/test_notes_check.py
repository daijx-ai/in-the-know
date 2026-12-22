"""duty-notes 检查：缺 actor、settle 无证据、settle 后还让点完成、you 里有路径。"""
import unittest
from helpers import Env
import xlys, brief, duty, settle, notes_check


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


class RecordingEvidence(Env):
    def setUp(self):
        super().setUp()
        self.write_config(sources={"minutes": True})
        self.cand_file("20261109-080000.json", [{
            "source": "chaoxi", "source_ref": "合成日程", "title": "确认展位",
            "type": "due", "due": "2026-11-09", "whose": "mine", "confidence": 1,
        }])
        self.merge()
        self.iid = next(iter(self.ledger()["items"]))
        self.ref = "展位讨论 · 00:02:15"

    def write(self, **kw):
        a = {"actor": "say", "did": "我已经决定换大展位", "you": "确认展位", **kw}
        n = {"generated": self.NOW, "advance": {self.iid: a}}
        xlys.write_json(self.data / "duty-notes.json", n)
        return n

    def test_other_speakers_suggestion_is_not_my_decision(self):
        # 合成对话：甲“我在考虑换展位”，乙“建议换大展位”。原事项来自日程。
        for kind, speaker in [("summary", "self"), ("transcript", "other"), ("transcript", "unknown")]:
            with self.subTest(kind=kind, speaker=speaker):
                n = self.write(recording={"kind":kind, "speaker":speaker, "ref":self.ref, "confirmed":True},
                               settle={"kind":"done", "evidence":"已根据会议摘要确认更换展位"})
                self.assertTrue(notes_check.check(n)[0])
                self.assertEqual(settle.plan(), [])
                b = brief.build(write_latest=False)
                self.assertEqual(b["counts"]["say"], 1)
                self.assertIn(self.ref, b["next"]["did"])
                self.assertIn("未确认", b["next"]["did"])
                self.assertNotIn("已经决定", duty.render_text())
                self.assertNotIn("已经决定", str(b))

    def test_summary_only_and_verified_transcript(self):
        self.write(recording={"kind":"summary","speaker":"unknown","confirmed":False,"ref":self.ref})
        b=brief.build(write_latest=False)
        self.assertIn("AI 摘要", b["next"]["did"])
        self.assertIn("说话人待核", b["next"]["did"])
        n=self.write(did="本人确认下周再选展位", recording={"kind":"transcript","speaker":"self",
                                                         "confirmed":True,"ref":self.ref})
        self.assertFalse(notes_check.check(n)[0])
        good=brief.build(write_latest=False)["next"]
        self.assertIn("本人确认下周再选展位",good["did"])
        self.assertIn(self.ref,good["did"])
        self.assertEqual(good["you"],"确认展位")

    def test_check_requires_basis_on_new_decisions_but_legacy_display_still_works(self):
        self.write(did="查看了场地图")
        self.assertEqual(notes_check.main(),1)
        self.assertEqual(brief.build(write_latest=False)["next"]["did"],"查看了场地图")
        self.write(did="查看了场地图", recording=None)
        self.assertEqual(notes_check.main(),0)

    def test_unconfirmed_self_and_missing_timestamp_do_not_prove_a_decision(self):
        for confirmed,ref in [(False,self.ref), (True,"合成讨论"), (True,"00:02:15")]:
            n = self.write(recording={"kind":"transcript","speaker":"self","confirmed":confirmed,"ref":ref})
            if confirmed:
                self.assertTrue(notes_check.check(n)[0])
            item = brief.build(write_latest=False)["next"]
            self.assertIn("未确认",item["did"])
            self.assertNotIn("已经决定",item["did"])
