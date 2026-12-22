import json
import sqlite3
from unittest.mock import patch
from helpers import Env
import app, brief, collect, dialogues, duty, merge, notes_check, route, settle, xlys


class EvidenceTests(Env):
    def test_named_owner_after_excerpt_and_multiple_assignees(self):
        self.lark([{"token": "A", "title": "项目周会", "start": "2026.11.08 20:00:00",
                    "todos": ["原型：" + "详情" * 35 + " @张三 @小明", "复核 @小明同学", "确认 @说话人1"]}])
        candidates, row = collect.collect_minutes(xlys.load_config(), "test")
        self.assertEqual([c["whose"] for c in candidates], ["mine", "others", "unsure"])
        self.assertTrue(candidates[0]["mention"])
        self.assertNotIn("小明", candidates[0]["quote"])
        self.cand_file("01.json", candidates)
        self.merge()
        snap = app.latest_raw("minutes")
        self.assertEqual(len(notes_check.unchecked_minutes(snap, self.ledger())), 3)
        self.assertEqual(xlys.bucket(next(iter(self.ledger()["items"].values())), {})[0], "ledger")
        self.cand_file("02.json", [dict(c, by="ai") for c in candidates])
        self.merge()
        self.assertFalse(notes_check.unchecked_minutes(snap, self.ledger()))

    def test_chat_ids_dates_roles_redaction_and_failed_source(self):
        home = self.tmp
        root = home / ".codex"
        root.mkdir()
        f = root / "messages.jsonl"
        def line(text, role="user", phase=None, date=self.NOW):
            return json.dumps({"timestamp": date, "type": "response_item",
                               "payload": {"type": "message", "role": role, "phase": phase,
                                           "content": [{"type": "input_text", "text": text}]}})
        f.write_text("\n".join([line("明天要交材料，联系 13800000000"), line("我明天交验证码 123456"),
                                line("我明天交旧表", date="2026-10-01T00:00:00+08:00"),
                                line("表单提交成功", "assistant", "final_answer"),
                                line("已提交错误草稿", "assistant", "commentary"),
                                line("# AGENTS.md 明天要交不相关文件")]))
        db = sqlite3.connect(root / "state_5.sqlite")
        db.execute("create table threads(id,rollout_path,source,thread_source,updated_at)")
        db.execute("insert into threads values ('example',?,'vscode','user',?)", (str(f), xlys.now().timestamp()))
        db.commit()
        db.close()
        with patch("dialogues.Path.home", return_value=home):
            result = dialogues.collect({"chat_providers": ["personal", "company"]})
            self.assertEqual(result["state"], "warn")
            snap = app.latest_raw("chats")
            self.assertEqual([s["kind"] for s in snap["signals"]], ["request", "receipt"])
            self.assertNotIn("13800000000", str(snap))
            self.assertEqual(dialogues.collect({"chat_providers": ["company"]})["state"], "fail")
            self.assertFalse(app.latest_raw("chats")["signals"])

    def test_neon_is_session_scoped(self):
        with patch("dialogues.Path.home", return_value=self.tmp), patch("dialogues.orca", side_effect=[
                {"agents": [{"agent": "antigravity", "orcaSessionId": "aa", "updatedAt": int(xlys.now().timestamp()*1000)}]},
                {"orcaSessionId": "aa", "entries": [{"kind": "message", "role": "user", "text": "我负责明天交图"}], "limited": True}]):
            self.assertEqual(dialogues.collect({"chat_providers": ["neon"]})["state"], "warn")
        s = app.latest_raw("chats")["signals"][0]
        self.assertIn("session_at", s)
        self.assertNotIn("at", s)

    def test_partial_receipt_keeps_remaining_step_and_cannot_settle(self):
        base = dict(source="wechat", source_ref="组内通知", title="交表并入群", whose="mine", due="2026-11-09")
        self.cand_file("01.json", [base])
        self.merge()
        iid = next(iter(self.ledger()["items"]))
        receipt = dict(ref="a", role="assistant", kind="receipt", excerpt="已经提交表单")
        req = dict(ref="b", role="user", kind="request", excerpt="我负责明天交报告")
        xlys.write_json(xlys.path("raw", "chats", "latest.json"), {"signals": [receipt, req], "scan_id": "review"})
        self.cand_file("02.json", [dict(base, chat_ref="a", title="核实入群", completed=True),
                                   dict(base, source="chats", source_ref="b", title="交报告")], reviewed_chat_scan="review")
        self.cand_file("03.json", [base])
        self.merge()
        led = self.ledger()
        self.assertEqual(len(led["items"]), 2)
        self.assertEqual(led["items"][iid]["title"], "核实入群")
        self.assertFalse(app.is_done(led["items"][iid], app.load_state(), led)[0])
        with self.assertRaises(ValueError):
            merge.merge_candidate(led, dict(base, source="chats", source_ref="a"), {})
        xlys.write_json(xlys.path("duty-notes.json"), {"generated": self.NOW, "advance": {
            iid: {"settle": {"kind": "done", "evidence": "助手回复提交表单成功"}}}})
        self.assertFalse(settle.plan())
        self.assertEqual(self.cx()["calls"], [])

    def test_opportunity_never_reenters_via_old_route_or_bundle(self):
        c = dict(source="wechat", source_ref="A", title="悬赏今天截止", type="decide", due="2026-11-09",
                 quote="@所有人 欢迎报名", whose="mine", mention=True)
        self.cand_file("01.json", [c, dict(c, source_ref="B", title="已报名，必须交材料")])
        self.merge()
        a, b = self.ledger()["items"]
        xlys.write_json(xlys.path("duty-notes.json"), {"generated": self.NOW, "bundles": [
            {"id": "bundle", "title": "混合", "ids": [a, b]}]})
        xlys.write_json(route.path_for(route.day_of()), {"generated": self.NOW, "steps": [
            {"id": "S1", "title": "报名", "item_ids": [a]}]})
        self.assertEqual([i["id"] for i in duty.build_duty()["need"]], [b])
        self.assertEqual(brief.build(False)["counts"]["you"], 1)
        self.assertFalse(route.build()["steps"])
        self.assertNotIn(a, [s["id"] for s in route.context()["open_items"]])
        with self.assertRaises(app.ActionError):
            route.mark("S1", "done")
        self.assertEqual(xlys.bucket(self.ledger()["items"][a], {"accepted": {a: {}}})[0], "ledger")

    def test_inactive_old_item_is_searchable_not_today(self):
        self.cand_file("01.json", [dict(source="wechat", source_ref="A", title="老报告待核", due="2026-11-01", whose="mine"),
                                   dict(source="wechat", source_ref="B", title="等小组拉你进群", type="wait", whose="mine"),
                                   dict(source="wechat", source_ref="C", title="等小组拉你进群后提交材料", type="wait", whose="mine")])
        self.merge()
        with patch.dict("os.environ", XLYS_NOW="2026-11-14T09:00:00+08:00"):
            d = duty.build_duty()
            self.assertEqual(d["need_n"], 0)
            self.assertEqual([e["title"] for e in d["backlog"]], ["老报告待核"])
            self.assertEqual(brief.build(False)["counts"]["stale"], 1)
            self.assertEqual([e["title"] for e in brief.all_entries(d) if not e.get("at")], ["等小组拉你进群后提交材料"])

    def test_work_roundup_matters_even_if_task_center_empty(self):
        import company
        cfg = dict(xlys.load_config(), work_meetings=["周会"])
        xlys.write_json(xlys.path("raw", "minutes", "latest.json"), {"minutes": [
            {"title": "项目周会", "start": self.NOW, "token": "sample"}]})
        text = "小明 01:15:30.250 \n我负责整理周报、查数、应用验证。\n说话人1 01:15:45.980\n我负责测试。"
        clips = list(company.excerpts(text, ["小明"]))
        with patch("company.query", return_value={"items": None, "has_more": False}), patch("company.meeting", return_value=clips):
            self.assertEqual(company.collect(cfg)["found"], 1)
        snap = app.latest_raw("company")
        self.assertTrue(snap["meetings"][0]["mentions"][0]["self"])
        self.write_config(sources={"company": True})
        self.assertEqual(notes_check.main(), 1)
        self.cand_file("01.json", [dict(source="company", source_ref="sample·01:15:30·应用", title="应用验证",
                                        dom="实习", whose="mine", work_next="对比自带做法")], reviewed_company_scan=snap["scan_id"])
        self.merge()
        self.assertEqual(notes_check.main(), 0)
        self.assertEqual(brief.build(False)["counts"]["ai"], 1)
        self.assertEqual(duty.build_duty()["need_n"], 0)
        self.assertEqual(next(r for r in duty.build_duty()["rooms"] if r["dom"]=="实习")["loose"][0]["title"], "应用验证")

    def test_reviewed_expired_notice_has_no_second_prompt(self):
        c = dict(source="wechat", source_ref="past", title="旧集训结束", whose="past", by="ai",
                 due="2026-11-01", mention=True, reason="活动结束")
        self.cand_file("01.json", [c, dict(c, source_ref="future", title="未来通知", due="2026-11-11")])
        self.merge()
        self.assertEqual([q["title"] for q in app.build_view()["D"]["tray"]], ["未来通知"])
        self.assertEqual(duty.ask(c["title"], record=False)["state"], "held")
        self.assertFalse(duty.build_duty()["need"])

    def test_chat_task_can_take_later_evidence_after_first_message_ages_out(self):
        task = dict(source="chats", source_ref="u", title="写报告并交表", whose="mine", by="ai")
        path = xlys.path("raw", "chats", "latest.json")
        xlys.write_json(path, {"signals": [dict(ref="u", role="user", kind="request", excerpt=task["title"])]})
        self.cand_file("01.json", [task])
        self.merge()
        xlys.write_json(path, {"signals": [dict(ref="a", role="assistant", kind="receipt", excerpt="报告已提交")]})
        self.cand_file("02.json", [dict(task, chat_ref="a", title="交表")])
        self.merge()
        row, = self.ledger()["items"].values()
        self.assertEqual(row["title"], "交表")
        self.assertEqual(row["chat_progress"]["ref"], "a")
        self.assertFalse(row.get("src_done"))
