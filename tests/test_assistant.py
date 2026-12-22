"""助理目录与待决清单这个来源，以及合并后把变化写回事项卡动态。全部是合成数据。"""
import json, os
from helpers import Env
import collect, xlys, writeback, app

DECISIONS = """# 待我决定

## 待定

| # | 事项 | 现状与依据 | 默认做法（我的建议） | 到期 |
|---|---|---|---|---|
| 1 | 合成：推送在哪看 | 现状甲 | 维持 `现状` | 11-23 |
| 3 | 合成：两个服务停不停 | 现状乙 | 不急 | 无 |

## 已定

| 日期 | 事项 | 决定 | 执行与回读 |
|---|---|---|---|
| 2026-11-08 | 合成：已经定过的 | 本人：“可以” | 做完了 |
"""

CARD = """# 合成考试

## 背景

合成背景。

## 下一步

1. 按[计划](x.md)复习第一章。
2. 周五前把错题过一遍。

## 资料入口

- 不该被当成下一步的一行
"""


class AssistantEnv(Env):
    def setUp(self):
        super().setUp()
        self.dec = self.tmp / "待我决定.md"
        self.dec.write_text(DECISIONS, encoding="utf-8")
        self.root = self.tmp / "助理"
        self.card = self.root / "学业" / "合成考试-1118"
        self.card.mkdir(parents=True)
        (self.card / "README.md").write_text(CARD, encoding="utf-8")
        (self.card / "动态.md").write_text("# 动态\n\n- 2026-11-01 建卡。\n", encoding="utf-8")
        other = self.root / "职业方向" / "合成简历"
        other.mkdir(parents=True)
        (other / "README.md").write_text("# 合成简历\n\n## 下一步\n\n本人逐条确认三条事实，再更新母版。\n", encoding="utf-8")
        (other / "动态.md").write_text("", encoding="utf-8")
        (self.root / "全局").mkdir()
        (self.root / "全局" / "关于我.md").write_text("不是事项卡", encoding="utf-8")
        self.assistant(writeback=False)

    def assistant(self, **over):
        a = {"decisions": str(self.dec), "cards_root": str(self.root), "writeback": True,
             "card_keywords": {"学业/合成考试-1118": ["合成考试"]}}
        a.update(over)
        self.write_config(sources={"assistant": True}, assistant=a)

    def later(self, minutes):
        """测试里时钟是固定的；两次采集要落在不同时刻，候选文件才不会重名。"""
        self._clock = getattr(self, "_clock", 0) + minutes
        os.environ["XLYS_NOW"] = f"2026-11-09T{9 + self._clock // 60:02d}:{self._clock % 60:02d}:00+08:00"

    def last_row(self):
        return [r for r in xlys.read_jsonl(self.data / "scanlog.jsonl") if r["source"] == "assistant"][-1]

    def run_collect(self):
        self.later(1)
        collect.main(["--only", "assistant"])
        files = sorted((self.data / "candidates").glob("*-collect.json"))
        return json.loads(files[-1].read_text())["items"]

    def log_line(self, card="学业/合成考试-1118"):
        return (self.root / card / "动态.md").read_text(encoding="utf-8")


class CollectAssistantTests(AssistantEnv):
    def test_reads_pending_table_and_next_steps_only(self):
        items = {c["source_ref"]: c for c in self.run_collect()}
        dec = items["待我决定·第1项"]
        self.assertEqual((dec["type"], dec["due"], dec["whose"]), ("decide", "2026-11-23", "mine"))
        self.assertEqual(dec["title"], "拍板：合成：推送在哪看")
        self.assertEqual(dec["quote"], "建议：维持 现状", "Markdown 记号要去掉")
        self.assertIsNone(items["待我决定·第3项"]["due"], "到期写“无”就是没有日期")
        self.assertFalse(any("已经定过的" in c["title"] for c in items.values()), "已定栏不读")
        steps = [c for r, c in items.items() if r.startswith("事项卡·学业/合成考试-1118·")]
        self.assertEqual(sorted(c["quote"] for c in steps), ["周五前把错题过一遍。", "按计划复习第一章。"])
        self.assertTrue(all(c["dom"] == "学校" and c["due"] is None for c in steps), "领域映射到房间；不从正文里猜截止")
        para = [c for r, c in items.items() if r.startswith("事项卡·职业方向/合成简历·")]
        self.assertEqual(len(para), 1, "没有列表时整段算一条")
        self.assertFalse(any("不该被当成" in c["quote"] or "关于我" in c["title"] for c in items.values()))
        row = self.last_row()
        self.assertEqual((row["state"], row["found"]), ("ok", 5))
        self.assertEqual(self.dec.read_text(encoding="utf-8"), DECISIONS, "来源只读")

    def test_row_leaving_pending_table_closes_it_once(self):
        self.run_collect(); self.merge()
        self.dec.write_text(DECISIONS.replace("| 1 | 合成：推送在哪看 | 现状甲 | 维持 `现状` | 11-23 |\n", ""), encoding="utf-8")
        closed = [c for c in self.run_collect() if c.get("completed")]
        self.assertEqual([c["source_ref"] for c in closed], ["待我决定·第1项"])
        self.merge()
        led = self.ledger()
        it = led["items"][xlys.stable_id("assistant", "待我决定·第1项")]
        self.assertTrue(app.is_done(it, app.load_state(), led)[0], "那一行挪走了，总账里就算了结")
        self.assertFalse(any(c.get("completed") for c in self.run_collect()), "了结只报一次")

    def test_unreadable_part_is_not_treated_as_done(self):
        self.run_collect()
        self.dec.unlink()
        items = self.run_collect()
        self.assertFalse(any(c.get("completed") for c in items), "这次没读到 ≠ 做完了")
        row = self.last_row()
        self.assertEqual(row["state"], "warn"); self.assertIn("待决清单读不到", row["note"])
        self.dec.write_text(DECISIONS, encoding="utf-8")
        self.assertFalse(any(c.get("completed") for c in self.run_collect()), "读回来以后也不该补报了结")

    def test_both_missing_fails_and_default_is_off(self):
        self.assistant(decisions=str(self.tmp / "nope.md"), cards_root=str(self.tmp / "nope"))
        self.assertEqual(self.run_collect(), [])
        self.assertEqual(self.last_row()["state"], "fail")
        n = len([r for r in xlys.read_jsonl(self.data / "scanlog.jsonl") if r["source"] == "assistant"])
        self.write_config()
        self.later(1); collect.main([])
        self.assertEqual(len([r for r in xlys.read_jsonl(self.data / "scanlog.jsonl") if r["source"] == "assistant"]), n, "没开就不采")
        st = {s["id"]: s["state"] for s in xlys.source_status([], xlys.load_config())}
        self.assertEqual(st["assistant"], "off")

    def test_partial_table_or_card_cannot_close_previous_items(self):
        self.run_collect()
        readme = self.card / "README.md"
        for table, card in (("## 待定\n| # | 事项 |\n| 1 | 残缺记录 |", b"# ..."),
                            (DECISIONS.replace("| 1 | 合成：推送在哪看 | 现状甲 | 维持 `现状` | 11-23 |", "| 1 | 半行 |"),
                             b"\xff")):
            self.dec.write_text(table, encoding="utf-8")
            readme.write_bytes(card)
            items = self.run_collect()
            self.assertFalse(any(c.get("completed") for c in items))
            self.assertEqual(self.last_row()["state"], "warn")
            self.assertTrue(any("合成简历" in c["title"] for c in items))
        self.dec.write_text(DECISIONS, encoding="utf-8")
        readme.write_text(CARD, encoding="utf-8")
        self.assertFalse(any(c.get("completed") for c in self.run_collect()))
        self.assertEqual(self.last_row()["state"], "ok")

    def test_missing_card_keeps_its_steps_and_empty_due_is_valid(self):
        self.run_collect()
        self.dec.write_text(DECISIONS.replace("| 无 |", "||"), encoding="utf-8")
        (self.card / "README.md").unlink()
        rows = self.run_collect()
        self.assertIsNone(next(c["due"] for c in rows if c["source_ref"] == "待我决定·第3项"))
        self.assertFalse(any(c.get("completed") for c in rows))
        self.assertEqual(self.last_row()["state"], "warn")
        (self.card / "README.md").write_text(CARD, encoding="utf-8")
        self.assertFalse(any(c.get("completed") for c in self.run_collect()))

    def test_empty_next_step_placeholders_ignored_without_dropping_real_or_mixed_actions(self):
        cases_empty = [
            "无",
            "暂无。",
            "（无）",
            "无。本人重新提起时再开。",
            "暂无，等本人后续再看。",
            "- 无。\n- 暂无待办。",
        ]
        for body in cases_empty:
            _, steps = collect.parse_next_steps(f"# 测试卡\n\n## 下一步\n\n{body}\n")
            self.assertEqual(steps, [], f"纯占位说明不应生成待办：{body!r}")

        cases_keep = [
            ("无。但周五前记得补交材料。", ["无。但周五前记得补交材料。"]),
            ("这三周不用回 4 个问题。", ["这三周不用回 4 个问题。"]),
            ("1. 暂无。\n2. 周五前把错题过一遍。", ["周五前把错题过一遍。"]),
        ]
        for body, want in cases_keep:
            _, steps = collect.parse_next_steps(f"# 测试卡\n\n## 下一步\n\n{body}\n")
            self.assertEqual(steps, want, f"真实动作或非纯占位安排不应误删：{body!r}")

    def test_placeholder_card_never_creates_active_todo_or_spurious_close(self):
        hold = self.root / "职业方向" / "暂缓测试"
        hold.mkdir(parents=True)
        (hold / "README.md").write_text("# 暂缓测试\n\n## 下一步\n\n无。本人重新提起时再开。\n", encoding="utf-8")
        items = self.run_collect()
        self.assertFalse(any("暂缓测试" in c["title"] for c in items))
        # 既有真实卡片仍完整保留、未误关
        self.assertTrue(any("合成简历" in c["title"] for c in items))
        self.assertFalse(any(c.get("completed") for c in items))
        # 第二次重复扫描仍稳定、无误报
        items2 = self.run_collect()
        self.assertFalse(any("暂缓测试" in c["title"] for c in items2))
        self.assertFalse(any(c.get("completed") for c in items2))


class WritebackTests(AssistantEnv):
    def setUp(self):
        super().setUp()
        self.assistant()

    def wechat(self, name, ref, title, **kw):
        self.cand_file(name, [{"source": "wechat", "source_ref": ref, "title": title, "quote": title, "type": "due",
                               "dom": "学校", "whose": "mine", "confidence": 0.9, "by": "ai", **kw}])

    def test_new_matching_item_logged_once(self):
        self.wechat("a.json", "群·1", "合成考试改到 11/20 下午", due="2026-11-20")
        self.merge()
        text = self.log_line()
        self.assertIn("- 2026-11-09 《心里有数》清点：新进一条“合成考试改到 11/20 下午”，截止 11/20（来源：微信）。", text)
        self.assertTrue(text.startswith("# 动态\n\n- 2026-11-01 建卡。\n"), "只追加，不改已有内容")
        self.wechat("b.json", "群·1", "合成考试改到 11/20 下午", due="2026-11-20")
        self.merge()
        self.assertEqual(self.log_line().count("新进一条"), 1, "同一个变化只记一次")

    def test_due_change_and_done_are_logged(self):
        self.wechat("a.json", "群·1", "合成考试时间", due="2026-11-20"); self.merge()
        self.wechat("b.json", "群·1", "合成考试时间", due="2026-11-18"); self.merge()
        self.assertIn("“合成考试时间”的截止从 11/20 改到 11/18", self.log_line())
        st = app.load_state(); st["done"][xlys.stable_id("wechat", "群·1")] = {"at": xlys.iso()}; app.save_state(st)
        self.merge()
        self.assertEqual(self.log_line().count("“合成考试时间”已了结"), 1)
        self.merge()
        self.assertEqual(self.log_line().count("已了结"), 1)

    def test_own_step_logs_only_when_closed(self):
        self.run_collect(); self.merge()
        self.assertNotIn("新进一条", self.log_line(), "卡片自己的下一步不回写成“新进”")
        (self.card / "README.md").write_text(CARD.replace("2. 周五前把错题过一遍。\n", ""), encoding="utf-8")
        self.run_collect(); self.merge()
        self.assertEqual(self.log_line().count("周五前把错题过一遍。”已了结"), 1)

    def test_skips_unrelated_folded_and_cards_without_log(self):
        self.wechat("a.json", "群·1", "跟哪张卡都没关系的事")
        self.wechat("b.json", "群·2", "别人的合成考试监考安排", whose="others", type="do")
        self.merge()
        self.assertEqual(self.log_line(), "# 动态\n\n- 2026-11-01 建卡。\n")
        (self.card / "动态.md").unlink()
        self.wechat("c.json", "群·3", "合成考试带计算器"); self.merge()
        self.assertFalse((self.card / "动态.md").exists(), "没有动态文件就不替它新建")

    def test_first_run_does_not_backfill_and_switch_off_is_silent(self):
        self.assistant(writeback=False)
        self.wechat("a.json", "群·1", "合成考试旧通知"); self.merge()
        led = self.ledger()
        for it in led["items"].values():
            it["first_seen"] = "2026-11-01T09:00:00+08:00"
        (self.data / "ledger.json").write_text(json.dumps(led, ensure_ascii=False))
        self.assertEqual(self.log_line().count("清点"), 0, "开关没开不写")
        self.assistant()
        self.assertEqual(writeback.run(), [], "第一次运行不翻 24 小时以前的旧账")
        self.assertEqual(self.log_line().count("清点"), 0)

    def test_dry_run_writes_nothing(self):
        self.wechat("a.json", "群·1", "合成考试改教室")
        self.assistant(writeback=False); self.merge(); self.assistant()
        self.assertEqual(len(writeback.run(dry=True)), 1)
        self.assertEqual(self.log_line().count("清点"), 0)
        self.assertFalse((self.data / "writeback.json").exists())


if __name__ == "__main__":
    import unittest; unittest.main()
