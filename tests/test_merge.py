import json, os
from helpers import Env
import xlys, merge, app

def C(**kw):
    base = {"source": "wechat", "source_ref": "示例2401班级群·11/9 09:55·李同学", "quote": "原话", "title": "补办学生证",
            "type": "do", "dom": "学校", "due": None, "due_note": "", "change": None, "whose": "mine", "reason": "点名", "confidence": 0.9, "by": "ai"}
    base.update(kw); return base

class MergeTests(Env):
    def test_stable_id_normalizes(self):
        a = xlys.stable_id("wechat", "示例2401班级群·11/9 09:55·李同学")
        b = xlys.stable_id("WeChat", " 示例2401班级群 · 11/9 09:55 · 李同学 ")
        self.assertEqual(a, b)
        self.assertNotEqual(a, xlys.stable_id("wechat", "示例2401班级群·11/9 09:56·李同学"))

    def test_idempotent_and_never_deletes(self):
        self.cand_file("20261109-080000.json", [C(), C(source_ref="群B·1", title="填成员统计表")])
        self.merge(); self.merge()
        led = self.ledger(); self.assertEqual(len(led["items"]), 2)
        self.cand_file("20261109-090000.json", [C()])  # 第二轮只剩一条
        self.merge()
        self.assertEqual(len(self.ledger()["items"]), 2, "候选里没了也不删")

    def test_user_state_preserved_across_merge(self):
        self.cand_file("20261109-080000.json", [C()]); self.merge()
        iid = next(iter(self.ledger()["items"]))
        app.apply_action(iid, "done", {})
        self.cand_file("20261109-090000.json", [C(title="补办学生证（改写）")]); self.merge()
        v = app.build_view()
        self.assertIn(iid, v["S"]["done"])
        self.assertEqual(v["D"]["items"][0]["t"], "补办学生证（改写）")

    def test_rule_folds_new_similar_but_not_protected(self):
        self.cand_file("20261109-080000.json", [C(source_ref="订餐群·1", title="帮忙订饭", dom="实习")]); self.merge()
        iid = next(iter(self.ledger()["items"]))
        app.apply_action(iid, "skip", {"why": "跟我没关系"})
        os.environ["XLYS_NOW"] = "2026-11-09T10:00:00+08:00"
        self.cand_file("20261109-100000.json", [
            C(source_ref="订餐群·2", title="再订一次饭", dom="实习"),
            C(source_ref="订餐群·3", title="订饭截止", dom="实习", due="2026-11-10"),
            C(source_ref="订餐群·4", title="@所有人 发票", dom="实习", quote="@所有人 明天前开发票"),
        ]); self.merge()
        D = app.build_view()["D"]
        rule = [r["text"] for r in D["folded"]["rule"]]
        self.assertEqual(rule, ["再订一次饭"])
        self.assertIn("按你 11/9 定的规则", D["folded"]["rule"][0]["reason"])
        titles = [i["t"] for i in D["items"]]
        self.assertIn("订饭截止", titles); self.assertIn("@所有人 发票", titles)

    def test_zero_false_block_buckets(self):
        self.cand_file("20261109-080000.json", [
            C(source_ref="m·1", whose="others", reason="@了张三", title="张三做海报"),
            C(source_ref="m·2", whose="past", reason="大会当天", title="会场引导"),
            C(source_ref="m·3", whose="unsure", reason="看不出", title="整理资料"),
            C(source_ref="m·4", whose="mine", confidence=0.4, title="写周报"),
            C(source_ref="m·5", whose="others", due="2026-11-12", title="别人的截止也不折叠"),
            C(source_ref="m·6", whose="past", change="A405→A406", title="考场变更"),
        ]); self.merge()
        D = app.build_view()["D"]
        self.assertEqual([r["text"] for r in D["folded"]["others"]], ["张三做海报"])
        self.assertEqual(D["folded"]["others"][0]["reason"], "@了张三")
        self.assertEqual([r["text"] for r in D["folded"]["past"]], ["会场引导"])
        self.assertEqual([r["text"] for r in D["folded"]["unsure"]], ["整理资料"])
        self.assertEqual(sorted(t["title"] for t in D["tray"]), sorted(["写周报", "别人的截止也不折叠", "考场变更"]))
        n = len(D["items"]) + len(D["tray"]) + sum(len(v) for v in D["folded"].values()) + len(D["reads"])
        self.assertEqual(n, 6, "任何候选都有去处")

    def test_change_history_due_and_location(self):
        self.cand_file("20261109-080000.json", [C(type="due", due="2026-11-12", title="实验报告")]); self.merge()
        self.cand_file("20261109-090000.json", [C(type="due", due="2026-11-11", title="实验报告", change="A405→A406")]); self.merge()
        it = next(iter(self.ledger()["items"].values()))
        self.assertEqual(it["due"], "2026-11-11")
        fields = [(h["field"], h["old"], h["new"]) for h in it["history"]]
        self.assertIn(("due", "2026-11-12", "2026-11-11"), fields)
        self.assertIn(("change", "截止 11/12 → 11/11", "A405→A406"), fields)
        self.assertEqual(it["change"], "A405→A406")
        self.merge()
        self.assertEqual(len(next(iter(self.ledger()["items"].values()))["history"]), 2, "重复合并不重复记历史")

    def test_ai_beats_rule_not_reverse(self):
        rule = C(source="minutes", source_ref="tok·会·0", whose="unsure", by="rule", title="规则标题")
        self.cand_file("20261109-080000-collect.json", [rule]); self.merge()
        self.cand_file("20261109-080500.json", [C(source="minutes", source_ref="tok·会·0", whose="mine", by="ai", title="AI 标题", reason="说话人1 答应的")]); self.merge()
        self.cand_file("20261109-090000-collect.json", [rule]); self.merge()
        it = next(iter(self.ledger()["items"].values()))
        self.assertEqual((it["whose"], it["title"], it["by"]), ("mine", "AI 标题", "ai"))

    def test_cross_source_dedupe_and_due_mismatch(self):
        self.cand_file("20261109-080000.json", [
            C(source="chaoxi", source_ref="清单·X", title="实验报告 1-4 发老师邮箱", type="due", due="2026-11-11"),
            C(source="wechat", source_ref="群·1", title="实验报告1-4发老师邮箱", type="due", due="2026-11-12")]); self.merge()
        led = self.ledger(); self.assertEqual(len(led["items"]), 1)
        it = next(iter(led["items"].values())); self.assertEqual(len(it["refs"]), 2)
        mm = app.build_view()["D"]["mismatches"]
        self.assertTrue(any(m["kind"] == "due" for m in mm))

    def test_routine_conflict_function(self):
        days = [{"date": "2026-11-09", "schedule": [{"id": "A", "title": "上班打卡", "repeat_rule": "weekly", "time": "09:00"},
                                                    {"id": "B", "title": "午餐", "repeat_rule": "daily"}]},
                {"date": "2026-11-10", "schedule": [{"id": "A", "title": "上班打卡", "repeat_rule": "weekly", "time": "09:00"}]}]
        r = xlys.routine_conflicts(days, {"value": "学校"}, {"学校": ["上班打卡"]})
        self.assertEqual(len(r), 1); self.assertEqual(r[0]["pause"]["from"], "2026-11-09"); self.assertEqual(r[0]["pause"]["to"], "2026-11-10")
        self.assertEqual(xlys.routine_conflicts(days, {"value": "公司"}, {"学校": ["上班打卡"]}), [])
        self.assertEqual(xlys.routine_conflicts(days, None, {"学校": ["上班打卡"]}), [])

    def test_freshness(self):
        cfg = xlys.load_config()
        log = [xlys.scanlog_row("minutes", "x", "ok", found=5)]
        log[0]["finished"] = "2026-11-08T12:00:00+08:00"
        s = {x["id"]: x for x in xlys.source_status(log, cfg, xlys.parse_time("2026-11-09T09:00:00+08:00"))}
        self.assertEqual(s["minutes"]["state"], "ok")
        s = {x["id"]: x for x in xlys.source_status(log, cfg, xlys.parse_time("2026-11-09T13:00:00+08:00"))}
        self.assertEqual(s["minutes"]["state"], "warn")
        s = {x["id"]: x for x in xlys.source_status(log, cfg, xlys.parse_time("2026-11-11T13:00:00+08:00"))}
        self.assertEqual(s["minutes"]["state"], "fail"); self.assertEqual(s["minutes"]["found"], 0)
        log.append({**xlys.scanlog_row("minutes", "x", "fail", note="授权过期"), "finished": "2026-11-09T08:00:00+08:00"})
        s = {x["id"]: x for x in xlys.source_status(log, cfg, xlys.parse_time("2026-11-09T09:00:00+08:00"))}
        self.assertEqual((s["minutes"]["state"], s["minutes"]["found"]), ("fail", 0), "失败不沿用旧数字")
        self.assertEqual(s["xxt"]["state"], "off")
        self.assertEqual(s["wechat"]["state"], "fail", "从没扫过的启用来源算缺口")

    def test_three_day_fail_halts(self):
        rows = [{**xlys.scanlog_row("minutes", "x", "fail", note="授权过期"), "finished": f"2026-11-0{d}T08:00:00+08:00"} for d in (7, 8, 9)]
        self.assertTrue(xlys.failing_streak(rows, "minutes"))
        self.assertFalse(xlys.failing_streak(rows[1:], "minutes"))
        for r in rows: xlys.append_jsonl(self.data / "scanlog.jsonl", r)
        self.merge()
        self.assertIn("minutes", self.ledger()["halted"])
        st = {s["id"]: s for s in xlys.source_status(xlys.read_jsonl(self.data / "scanlog.jsonl"), xlys.load_config())}
        self.assertIn("连续 3 天失败", st["minutes"]["note"])

if __name__ == "__main__":
    import unittest; unittest.main()
