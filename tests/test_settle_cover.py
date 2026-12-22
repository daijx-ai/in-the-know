"""自动了结只结证据覆盖到的成员：一组里另有截止的交付不能跟着整组被勾掉，之后也要在自己的截止前单独看得到。全部是合成数据。"""
import json
import os
from helpers import Env
import app, brief, duty, merge, notes_check, settle

BASE = dict(source="wechat", type="due", dom="学校", whose="mine", confidence=0.9, reason="合成")
EXAM = dict(BASE, source_ref="课程群·11/12 09:00·老师", title="课程甲 期末考试 11/19 9:50–11:50", due="2026-11-19")
PRINT = dict(BASE, source_ref="课程群·11/12 09:05·老师", title="课程甲 开卷资料：11/19 开考前打印", type="do", due="2026-11-19")
HOMEWORK = dict(BASE, source_ref="课程群·11/12 19:05·老师", title="课程甲 平台作业尽量在 11/19 前做完；调研作业可延到 12/15",
                due="2026-11-19")
PRACTICE = dict(BASE, source_ref="课程群·11/10 08:00·老师", title="课程甲 独立实践：11/17 起每周二第 6–9 节", due="2026-11-17")
K1 = dict(BASE, source_ref="课程群·11/12 10:00·老师", title="课程考试", due="2026-11-19")
K2 = dict(BASE, source_ref="课程群·11/12 10:05·老师", title="交项目报告", due="2026-12-15")
K2_TEXT = dict(K2, title="常规作业尽量11/19前做完；小组报告可延到12/15", due="2026-11-19")
K2_NOTE = dict(K2, title="课程报告", due="2026-11-19", due_note="初稿 11月19日，最后交付延期至12月15日")
COPY = dict(K1, source_ref="同学群·11/13 10:00·同学")   # 同一条通知在另一个群的副本
EVIDENCE = "11/19 周四 09:41 本人说已到考场，考试已考完；实践课和作业另有条目。"
OPEN = ("you", "say", "ai", "wait")


class SettleCoverTests(Env):
    NOW = "2026-11-25T07:30:00+08:00"

    def load(self, items):
        self.cand_file("01.json", items)
        merge.main([])
        ids = {v["title"]: k for k, v in self.ledger()["items"].items()}
        return [ids[i["title"]] for i in items]

    def notes(self, ids, settle_=None, advance=None, due="2026-11-19", title="课程考试"):
        bd = {"id": "B-x", "title": title, "dom": "学校", "ids": ids}
        if due:
            bd["due"] = due
        a = {"did": "考试已考完", "you": "", "actor": "wait", "settle": settle_}
        (self.data / "duty-notes.json").write_text(json.dumps(
            {"generated": self.NOW, "by": "ai", "bundles": [bd], "advance": advance or {"B-x": a}}, ensure_ascii=False))

    def at(self, day):
        os.environ["XLYS_NOW"] = f"2026-{day}T07:30:00+08:00"

    def done(self, iid):
        led = self.ledger()
        return app.is_done(led["items"][iid], app.load_state(), led)[0]

    def entry(self, iid):
        return next(e for e in duty._entries(self.ledger(), app.load_state(), duty.load_notes(), duty.xlys.now())[0]
                    if iid in e["ids"])

    def where(self, iid):
        """iid 在真实简报分组里的位置：(组, 那一行的 id)；不在简报里返回 (None, None)。"""
        _, idmap = brief._raw(duty.build_duty())
        for row_id, (key, ids) in idmap.items():
            if iid in ids:
                return key, row_id
        return None, None

    # ---- 原例：没写 ids 的考试证据，一条都不替他结；另有截止的各自单列
    def test_real_shape_without_ids_settles_nothing_and_splits(self):
        exam, prt, hw, prac = self.load([EXAM, PRINT, HOMEWORK, PRACTICE])
        self.notes([exam, prt, hw, prac], {"kind": "done", "evidence": EVIDENCE})
        self.assertEqual(settle.apply(), [])
        self.assertFalse(any(self.done(i) for i in (exam, prt, hw, prac)))
        self.assertEqual(self.entry(hw)["ids"], [hw])
        self.assertEqual(self.entry(hw)["date"], "2026-12-15", "原文“可延到 12/15”按 12/15 显示")
        self.assertEqual(self.ledger()["items"][hw]["due"], "2026-11-19", "总账日期不动")
        self.assertIsNone(self.entry(hw)["advance"])
        self.assertNotEqual(self.where(hw)[0], "stale")

    def test_explicit_ids_settle_only_listed(self):
        exam, prt, hw, prac = self.load([EXAM, PRINT, HOMEWORK, PRACTICE])
        self.notes([exam, prt, hw, prac], {"kind": "done", "evidence": EVIDENCE, "ids": [exam, prt]})
        rows = settle.apply()
        self.assertEqual(sorted(rows[0]["ids"]), sorted([exam, prt]))
        self.assertNotIn("作业", rows[0]["title"])
        self.assertFalse(self.done(hw) or self.done(prac))
        self.assertEqual(self.where(prac)[1], prac, "已过期但独立的实践课单列，不藏进已替你结掉")
        self.assertEqual(self.cx()["calls"], [])

    # ---- 验收补充的四种误结
    def test_reported_false_settles(self):
        cases = {
            "同月日不同年": ([K1, dict(COPY, due="2027-11-19")], {}),
            "无日字后缀": ([K1, dict(COPY, due_note="延到12月15交")], {}),
            "ids 是字符串": ([K1, COPY], {"ids": "K1"}),
            "ids 为空": ([K1, COPY], {"ids": []}),
            "ids 异组": ([K1, COPY], {"ids": ["Kother000000"]}),
            "ids 非字符串": ([K1, COPY], {"ids": [1]}),
            "同日不同义务": ([K1, dict(K2, due="2026-11-19")], {}),
            "报告 2-1 / 2-2": ([dict(K1, title="计量实验报告 2-1"), dict(COPY, title="计量实验报告 2-2")], {}),
            "第一章 / 第二章": ([dict(K1, title="计量实验报告第一章"), dict(COPY, title="计量实验报告第二章")], {}),
            "提交 / 纸质版": ([dict(K1, title="计量实验报告提交"), dict(COPY, title="计量实验报告提交后还要交纸质版")], {}),
        }
        for name, (items, extra) in cases.items():
            with self.subTest(name):
                self.tearDown(); self.setUp()
                ids = self.load(items)
                self.notes(ids, {"kind": "done", "evidence": EVIDENCE, **extra})
                self.assertEqual(settle.apply(), [])
                self.assertFalse(any(self.done(i) for i in ids))

    def test_mixed_valid_and_foreign_ids_settle_nothing(self):
        a, b = self.load([K1, K2])
        self.notes([a, b], {"kind": "done", "evidence": EVIDENCE, "ids": [a, "Kother000000"]})
        self.assertEqual(settle.apply(), [])

    # ---- 不能误伤
    def test_same_matter_duplicates_still_settle_whole(self):
        ia, ib = self.load([K1, dict(COPY, title="课程考试。")])   # 只差标点的同一条通知
        self.notes([ia, ib], {"kind": "done", "evidence": EVIDENCE})
        self.assertEqual(sorted(settle.apply()[0]["ids"]), sorted([ia, ib]))

    def test_single_item_settle_unchanged(self):
        (hw,) = self.load([HOMEWORK])
        (self.data / "duty-notes.json").write_text(json.dumps({"generated": self.NOW, "advance": {
            hw: {"settle": {"kind": "done", "evidence": "平台显示调研作业已提交"}, "you": ""}}}, ensure_ascii=False))
        settle.apply()
        self.assertTrue(self.done(hw))

    def test_missing_evidence_keeps_same_date_bundle(self):
        a, b = self.load([K1, dict(K2, due="2026-11-19")])
        for s in (None, {"kind": "done", "evidence": " "}):
            with self.subTest(settle=s):
                self.notes([a, b], s)
                self.assertEqual(settle.plan(), [])
                self.assertEqual(self.entry(b)["id"], "B-x", "没有了结、日期也一致时整组照旧显示")

    # ---- 只剩一个活成员：不拿整组的证据给它补结
    def test_last_open_member_not_settled_by_group_evidence(self):
        a, b = self.load([K1, dict(K2, due="2026-11-19")])
        app.apply_action(a, "done", None)
        self.at("11-26")
        self.notes([a, b], {"kind": "done", "evidence": EVIDENCE})
        self.assertEqual(settle.apply(), [])
        self.assertFalse(self.done(b))
        self.assertEqual(self.entry(b)["ids"], [b])

    # ---- 跨日：值班记录过了 36 小时、旧组还在，独立交付在自己截止前看得到
    def test_cross_day_independent_delivery_visible(self):
        for label, item, extra in (("无 ids", K2, {}), ("显式 ids", K2, "K1"), ("原文延期", K2_TEXT, {}),
                                   ("备注延期至", K2_NOTE, {})):
            with self.subTest(label):
                self.tearDown(); self.setUp()
                k1, k2 = self.load([K1, item])
                self.notes([k1, k2], {"kind": "done", "evidence": EVIDENCE, **({"ids": [k1]} if extra == "K1" else {})})
                settle.apply()
                self.assertFalse(self.done(k2))
                self.assertEqual(self.done(k1), extra == "K1")
                self.assertNotEqual(self.where(k2)[0], "stale", "第一天")
                for day in ("11-28", "12-14", "12-15"):
                    self.at(day)
                    key, row = self.where(k2)
                    self.assertNotEqual(key, "stale", day)
                    self.assertNotEqual(key, "settled", day)
                    if day != "11-28":
                        self.assertIn(key, OPEN, day)
                        self.assertEqual(row, k2, "单列，不挂在组标题下")
                self.assertEqual(self.ledger()["items"][k2]["due"], item["due"])

    # ---- 撤回与本人决定
    def test_undo_manual_and_reschedule(self):
        exam, prt, hw, prac = self.load([EXAM, PRINT, HOMEWORK, PRACTICE])
        app.apply_action(prac, "done", None)
        app.apply_action(hw, "setdue", {"date": "2026-11-27"})
        self.notes([exam, prt, hw, prac], {"kind": "done", "evidence": EVIDENCE, "ids": [exam, prt]})
        settle.apply()
        self.assertTrue(self.done(prac))
        self.assertNotIn(prac, app.load_state()["auto"])
        self.assertEqual(self.entry(hw)["date"], "2026-11-27", "他改过的日期优先于原文延期")
        app.undo()
        self.assertFalse(self.done(exam) or self.done(prt))
        self.assertEqual(settle.plan(), [], "撤回过的不再自动结")
        self.assertNotEqual(self.where(hw)[0], "settled")

    def test_text_deadline_only_explicit_extension(self):
        f = settle.text_deadline
        self.assertEqual(f("初稿 11月19日，最后交付延期至12月15日", "2026-11-19"), "2026-12-15")
        self.assertEqual(f("小组报告可延到12/15", "2026-11-19"), "2026-12-15")
        self.assertIsNone(f("初稿 11月19日，12/3 开会讨论", "2026-11-19"), "背景日期不是截止")
        self.assertIsNone(f("会议改到12/3", "2026-11-19"))
        self.assertIsNone(f("延到12/1，也可能延到12/15", "2026-11-19"), "两个延期日期，有歧义")
        self.assertIsNone(f("延到11/10", "2026-11-19"), "比原日期早，不改")
        self.assertIsNone(f("延到12/15", None))

    def test_text_deadline_hedged_or_unrelated_keeps_early_date(self):
        for text in ("报告不能延期到12月15日", "申请延期至12月15日，尚未批准", "是否延到 12/15 待确认",
                     "报告原定11月19日，会议延期至12月15日，提交要求不变", "前次延期至12月15日已取消",
                     "报告原定11月19日，会议延期至12月15日"):
            with self.subTest(text):
                self.assertIsNone(settle.text_deadline(text, "2026-11-19"))
        # 接进值班页：考试按 ids 结掉后，这条单列、仍按 11/19 显示、留在能看到的分组，不进“已替你结掉”
        hedged = dict(K2, title="课程报告", due="2026-11-19", due_note="申请延期至12月15日，尚未批准")
        k1, k2 = self.load([K1, hedged])
        self.notes([k1, k2], {"kind": "done", "evidence": EVIDENCE, "ids": [k1]})
        settle.apply()
        self.assertEqual(self.entry(k2)["ids"], [k2])
        self.assertEqual(self.entry(k2)["date"], "2026-11-19")
        key, row = self.where(k2)
        self.assertEqual(row, k2)
        self.assertIn(key, OPEN + ("stale",))

    # ---- 生产者契约：合并的一组写 settle 必须带 ids（notes_check 拦，扫描写完必须跑到通过）
    def test_producer_contract_and_old_records(self):
        sign = dict(BASE, source_ref="社团群·11/9 08:00·社长", title="社团活动报名", due="2026-11-24", type="do")
        pay = dict(sign, source_ref="社团群·11/9 08:05·社长", title="社团活动交钱")
        a, b = self.load([sign, pay])
        cancel = {"kind": "moot", "evidence": "社团群 11/9 08:30 社长：“周日活动取消，钱不用交了”"}
        notes = lambda s: {"generated": self.NOW, "bundles": [{"id": "B-shetuan", "ids": [a, b]}],
                           "advance": {"B-shetuan": {"did": "活动取消", "you": "", "settle": s}}}
        errs = notes_check.check(notes(cancel))[0]
        self.assertTrue(any("要加 ids" in e for e in errs), "旧格式（整组证据、不写 ids）要求生产者补上")
        self.assertFalse(notes_check.check(notes({**cancel, "ids": [a, b]}))[0])
        self.assertTrue(notes_check.check(notes({**cancel, "ids": "K1"}))[0])
        # 旧格式到了值班页：一条都不替他结，两条都还看得到
        (self.data / "duty-notes.json").write_text(json.dumps(notes(cancel), ensure_ascii=False))
        self.assertEqual(settle.apply(), [])
        self.assertTrue(all(self.where(i)[0] in OPEN for i in (a, b)))
        # 补上 ids 后整组照旧了结（原 test_brief 的整组了结断言由此覆盖）
        (self.data / "duty-notes.json").write_text(json.dumps(notes({**cancel, "ids": [a, b]}), ensure_ascii=False))
        self.assertEqual(sorted(settle.apply()[0]["ids"]), sorted([a, b]))
        # 已经记下的自动了结是旧记录：下一轮 notes 又没写 ids，也不撤回、不重复结，仍在“已替你结掉”
        (self.data / "duty-notes.json").write_text(json.dumps(notes(cancel), ensure_ascii=False))
        self.assertTrue(self.done(a) and self.done(b))
        self.assertEqual(settle.plan(), [])
        self.assertEqual(self.where(a)[0], "settled")

    # ---- 实案组合：标题写“可延到”，备注另一分句写查询能力（含“未”“不”），延期本身没被否定
    COMBO = dict(BASE, source_ref="课程群·11/12 19:06·老师", title="普通作业尽量在 11/19 考试前交；‘小组报告’可延到 12/15",
                 due="2026-11-19", due_note="未接入，查不到还剩哪些作业；小组报告截止 12/15")

    def test_combo_note_other_clause_does_not_block_extension(self):
        f = settle.text_deadline
        t = self.COMBO["title"] + "\n"
        self.assertEqual(f(t + self.COMBO["due_note"], "2026-11-19"), "2026-12-15")
        for note in ("未接入，查不到还剩哪些作业；小组报告延期未批", "未接入，查不到还剩哪些作业；延期取消",
                     "小组报告延期申请中", "延期待确认"):
            with self.subTest(note):
                self.assertIsNone(f(t + note, "2026-11-19"))

    def test_combo_real_flow_entries_apply_36h_brief(self):
        for label, ids in (("不写 ids", None), ("ids 只列考试两条", "exam")):
            with self.subTest(label):
                self.tearDown(); self.setUp()
                exam, prt, hw, prac = self.load([EXAM, PRINT, self.COMBO, PRACTICE])
                s = {"kind": "done", "evidence": EVIDENCE, **({"ids": [exam, prt]} if ids else {})}
                self.notes([exam, prt, hw, prac], s, title="课程甲：11/19 考试 + 实践课 + 作业")
                self.assertEqual(self.entry(hw)["ids"], [hw])                       # _entries：单列
                self.assertEqual(self.entry(hw)["date"], "2026-12-15")
                rows = settle.apply()                                                # apply：不结作业
                self.assertNotIn(hw, [i for r in rows for i in r["ids"]])
                self.assertFalse(self.done(hw))
                self.assertEqual(self.done(exam), bool(ids))
                for day in ("11-28", "12-14", "12-15"):                             # 值班记录已过 36 小时，旧组仍在
                    self.at(day)
                    key, row = self.where(hw)
                    self.assertNotIn(key, ("stale", "settled"), day)
                    if day != "11-28":
                        self.assertIn(key, OPEN, day)
                        self.assertEqual(row, hw, day)
                self.assertEqual(self.ledger()["items"][hw]["due"], "2026-11-19")

    # ---- 整条的反向证据：问句、条件、仍按原计划/原截止，在分句之前就排除
    def test_reverse_evidence_anywhere_blocks_extension(self):
        f = settle.text_deadline
        for text in ("报告延期到12月15日？", "如果有雨，报告延期至12月15日", "报告延期到12月15日，最后还是按原计划",
                     "报告延期到12月15日，作业截止仍按11月19日", "报告延期到12月15日吗", "报告延期至12月15日，已撤回",
                     "报告延期至12月15日（视情况）"):
            with self.subTest(text):
                self.assertIsNone(f(text, "2026-11-19"))
        # 正例：肯定、相关、只说别的能力的负词不挡
        self.assertEqual(f("报告延期到12月15日", "2026-11-19"), "2026-12-15")
        self.assertEqual(f("初稿 11月19日，最后交付延期至12月15日", "2026-11-19"), "2026-12-15")
        self.assertEqual(f(self.COMBO["title"] + "\n" + self.COMBO["due_note"], "2026-11-19"), "2026-12-15")

    def test_invalid_dates_never_crash_or_extend(self):
        f = settle.text_deadline
        self.assertIsNone(f("报告延期到2月30日", "2026-11-19"))
        self.assertIsNone(f("报告延期到13/45", "2026-11-19"))
        for bad in ("2026-13-01", "11/19", "", None, 20261119):
            with self.subTest(bad=bad):
                self.assertIsNone(f("报告延期到12月15日", bad))
        group = [{"id": "a", "title": "x", "note": "", "date": "2026-11-19"}, {"id": "b", "title": "x", "note": "", "date": "2026-11-19"}]
        self.assertEqual(settle.covered({"settle": {"kind": "done", "evidence": "证据证据证据证据"}}, group, group, "2026-11-3x"), set())
        bad = dict(K2, title="课程报告", due="2026-11-19", due_note="报告延期到2月30日")
        k1, k2 = self.load([K1, bad])
        self.notes([k1, k2], {"kind": "done", "evidence": EVIDENCE, "ids": [k1]})
        settle.apply()
        self.assertEqual(self.entry(k2)["date"], "2026-11-19")
        self.assertIn(self.where(k2)[0], OPEN + ("stale",))
