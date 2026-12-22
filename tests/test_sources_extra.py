"""真实缺口的合成回归。不得连接用户的学习通或微信。"""
import contextlib
import json
import sqlite3
from unittest.mock import patch

from helpers import Env
import app, chaoxing, collect, coverage_check, dialogues, duty, merge, xlys


class Sources(Env):
    def test_neon_more_than_one_page_current_epoch_and_roles_only(self):
        root = self.tmp / "Library/Application Support/Orca History Trial"
        root.mkdir(parents=True)
        now = int(xlys.now().timestamp() * 1000)
        with contextlib.closing(sqlite3.connect(root / "agent-session-domain.db")) as db:
            db.executescript("""
                CREATE TABLE agent_session_records(session_id,record_json);
                CREATE TABLE journal_chat_state(session_id,epoch);
                CREATE TABLE journal_items(session_id,epoch,ordinal,kind,message_role,hidden,root,subagent_row,payload_json);
                INSERT INTO agent_session_records VALUES('aa','{"provider":"antigravity"}');
                INSERT INTO journal_chat_state VALUES('aa',2);
            """)
            for i in range(107):
                body = {"observedAt": now - (8*86400000 if i == 101 else 0), "body": {
                    "role": "user", "blocks": [{"type": "text", "text": f"我负责明天交第{i}份报告"}]}}
                db.execute("INSERT INTO journal_items VALUES('aa',?,?,?,?,?,?,?,?)",
                           (1 if i == 102 else 2, i, "tool" if i == 103 else "message", "user",
                            int(i == 104), int(i != 105), int(i == 106), json.dumps(body)))
            db.commit()
        agents = [{"agent": "antigravity", "orcaSessionId": "aa", "updatedAt": now}]
        with patch("dialogues.Path.home", return_value=self.tmp), patch("dialogues.orca", return_value={"agents": agents}) as cli:
            self.assertEqual(dialogues.collect({"chat_providers": ["neon"]})["state"], "ok")
        cli.assert_called_once_with("list")
        snap = app.latest_raw("chats")
        self.assertEqual(len(snap["signals"]), 101)
        self.assertEqual(snap["neon"]["messages"], 101)
        self.assertEqual(snap["signals"][0]["at"], self.NOW)

    def test_missing_shard_visible_progress_is_separate_and_recoverable(self):
        old = "2026-11-01T07:00:00+08:00"
        at = "2026-11-09T08:56:00+08:00"
        self.assertTrue(coverage_check._gap({"state": "ok", "coverage": "partial_missing_key"}, xlys.now()))
        led = dict(merge.blank_ledger(), wechat_cursor={"甲": old})
        meta = dict(status="partial_missing_key", visible_at=at, until=self.NOW, missing_key_shards=["1"],
                    read_groups=["甲"], pages_complete=True, readable_shards=1, total_shards=2)
        row = dict(source="wechat", state="warn", coverage=meta, finished=self.NOW, read="8 条")
        doc = dict(scans=[row], wechat_cursor={"甲": self.NOW})
        for broken in (dict(meta, truncated=True), dict(meta, has_more=True), dict(meta, visible_at="2036-05-03 17:00")):
            merge.advance_wechat_cursor(led, dict(doc, scans=[dict(row, coverage=broken)]))
            self.assertNotIn("wechat_visible_cursor", led)
        merge.advance_wechat_cursor(led, doc)
        self.assertEqual(led["wechat_cursor"]["甲"], old)
        self.assertEqual(led["wechat_visible_cursor"]["甲"]["until"], self.NOW)
        self.write_config(wechat={"tiers": {"自己读": ["甲"]}})
        wx = next(s for s in xlys.source_status([row], xlys.load_config(), ledger=led) if s["id"] == "wechat")
        self.assertIsNone(wx["coverage_at"])
        self.assertEqual(wx["visible_at"], at)
        self.assertEqual(wx["read"], "8 条")
        self.assertIn("密钥缺失", wx["note"])
        self.assertIn("2 个消息分片中的 1 个", wx["note"])
        headline = duty.stale_scan_note(xlys.now(), xlys.now(), [wx], True)
        self.assertIn("微信仅部分可读", headline)
        self.assertIn("08:56", headline)
        self.assertNotIn("11/1 ", headline)
        merge.advance_wechat_cursor(led, dict(doc, scans=[dict(row, state="ok", coverage="complete")]))
        self.assertEqual(led["wechat_cursor"]["甲"], self.NOW)
        self.assertFalse(led["wechat_visible_cursor"])

    def test_course_list_clicks_only_navigation_and_reports_login(self):
        home = 'listitem "小明"\niframe\n我学的课\n当前展示的是 2026-2027第一学期\ne9 link href=/courselist/opencoursenewfy?id=1\n text "营销"\n text "教师姓名：老师"'
        menu = '营销\ne11 link "作业"\ne12 link "考试"\niframe\n frame f1 (mooc1.chaoxing.com)\n'
        responses = iter([home, menu, menu + '作业列表\n f1e4 link "调研 ; 待批阅"', menu + "暂无考试"])
        actions = []

        def call(name, **kwargs):
            if name == "open":
                return "tab: 12345678"
            if name == "snapshot":
                return next(responses)
            if name == "click":
                actions.append(kwargs["ref"])
                return "new tab: 23456789"
            self.assertEqual(name, "close")
            return ""
        self.write_config(sources={"xxt": True}, me_names=["小明"])
        with patch.object(chaoxing, "browser", return_value=contextlib.nullcontext(call)):
            collect.main(["--only", "xxt"])
        snap = app.latest_raw("xxt")
        self.assertEqual(snap["state"], "ok")
        self.assertEqual(actions, ["e9", "e11", "e12"])
        self.assertNotIn("教师姓名", str(snap))
        responses = iter(["用户登录"])
        with patch.object(chaoxing, "browser", return_value=contextlib.nullcontext(call)):
            self.assertEqual(chaoxing.collect(xlys.load_config())["state"], "fail")
        self.assertFalse(app.latest_raw("xxt")["courses"])
        with self.assertRaises(chaoxing.Gap):
            chaoxing.courses(home, ["别人"])
        with self.assertRaises(chaoxing.Gap):
            chaoxing.entries(menu + "加载中", "作业")
        with self.assertRaises(chaoxing.Gap):
            chaoxing.entries(menu + '作业列表\n f1e4 link "调研 ; 待批阅"\n下一页', "作业")

    def test_xxt_evidence_is_verified_and_stale_reminders_do_not_reopen(self):
        led = merge.blank_ledger()
        stats = dict(new=0, changed=0, skipped=0)
        base = dict(source="wechat", source_ref="班群", title="交作业", whose="mine")
        iid = merge.merge_candidate(led, base, stats)
        snap = dict(state="ok", scanned=self.NOW, scan_id="review", courses={"课程": {"作业": [
            dict(ref="a", title="调研作业", status="待批阅"), dict(ref="b", title="小组实验", status="未交")]}})
        xlys.write_json(xlys.path("raw", "xxt", "latest.json"), snap)
        for ref in ["a", "b", "not-real"]:
            with self.assertRaises(ValueError):
                merge.merge_candidate(led, dict(base, source="xxt", source_ref=ref), stats)
        with self.assertRaises(ValueError):
            merge.merge_file(led, {"reviewed_xxt_scan": "old"}, stats)
        merge.merge_file(led, dict(items=[dict(base, whose="past", xxt_ref="a", title="待批阅")],
                                   reviewed_xxt_scan="review"), stats)
        merge.merge_candidate(led, dict(base, whose="past", xxt_ref="a", title="待批阅"), stats)
        merge.merge_candidate(led, base, stats)
        it = led["items"][iid]
        self.assertEqual(len(it["history"]), 1)
        self.assertEqual(it["title"], "待批阅")
        state = app.load_state()
        self.assertTrue(app.is_done(it, state, led)[0])
        state["reopened"][iid] = self.NOW
        self.assertFalse(app.is_done(it, state, led)[0])
        self.assertEqual(xlys.bucket(it, state)[0], "ledger")
        self.assertFalse(self.cx()["calls"])
