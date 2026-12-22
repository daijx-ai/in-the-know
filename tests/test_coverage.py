"""微信覆盖提示的回归；只用合成账本、扫描记录和本机 fake 来源。"""
import json
from unittest import mock
from helpers import Env
import brief, coverage_check, duty, push, snapshot, xlys


class CoverageTests(Env):
    NOW = "2026-12-12T11:00:00+08:00"

    def setup_coverage(self, cursors, groups=None, state="ok", reason="", generated="2026-12-12T07:40:00+08:00"):
        self.write_config(automation_id="launchd", wechat={"tiers": {"自己读": groups or ["合成甲群", "合成乙群"]}})
        xlys.write_json(self.data / "ledger.json", {"items": {}, "wechat_cursor": cursors})
        xlys.write_json(self.data / "duty-notes.json", {"generated": generated, "advance": {}, "bundles": [], "fresh": []})
        rows = [{"source": "wechat", "state": state, "started": "2026-12-12T07:30:00+08:00",
                 "finished": "2026-12-12T07:40:00+08:00", "note": reason}]
        (self.data / "scanlog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return rows

    def view(self):
        return brief.build(write_latest=False)

    def test_fresh_brief_cannot_hide_old_wechat_or_permission_failure(self):
        self.setup_coverage({"合成甲群": "2026-12-09T07:32:00+08:00", "合成乙群": "2026-12-09T07:30:00+08:00"}, state="fail", reason="PermissionError: Operation not permitted")
        b = self.view()
        self.assertTrue(b["stale_scan"])
        self.assertIn("简报上次生成于今天 07:40", b["stale_note"])
        self.assertIn("最早的已确认读取进度是 12/9 07:30", b["stale_note"])
        self.assertIn("系统权限不足", b["stale_note"])
        self.assertNotIn("07:40 之后的微信", b["stale_note"])
        self.assertNotIn("从未", b["stale_note"])

    def test_retry_and_halt_are_not_extra_days_or_proof_of_recovery(self):
        import merge, scan_needed
        groups = [f"合成群{i}" for i in range(39)]
        self.setup_coverage(dict.fromkeys(groups, "2026-12-09T07:32:00+08:00"), groups=groups)
        now = xlys.parse_time("2026-12-13T10:00:00+08:00")
        log = self.data / "scanlog.jsonl"
        log.write_text("")
        for day, hour, count in [(10, 10, 1), (11, 7, 2), (12, 12, 3), (12, 14, 4), (13, 8, 5)]:
            t = f"2026-12-{day}T{hour:02}:10:00+08:00"
            row = {"source": "wechat", "state": "fail", "finished": t,
                   "note": f"PermissionError（连续第 {count} 天）；游标未推进"}
            merge.merge_file(merge.blank_ledger(), {"scans": [row]}, {})
            if hour == 12:
                xlys.append_jsonl(log, {**row, "halted": True, "note": "已停用每日扫描"})
        rows = xlys.read_jsonl(log)
        led = self.ledger()
        led["halted"] = {"wechat": {"at": rows[3]["finished"], "automation_disabled": True}}
        cfg = xlys.load_config()
        note = coverage_check.coverage(led, cfg, now, rows)["note"]
        self.assertIn("39 个微信群", note)
        self.assertIn("12/9 07:32", note)
        self.assertIn("连续 4 天", note)
        self.assertIn("主扫描", note)
        self.assertIn("系统权限不足", note)
        self.assertNotIn("第 5 天", rows[-1]["note"])
        self.assertIn("游标未推进", rows[-1]["note"])
        with mock.patch.object(scan_needed, "done_today", return_value=True), mock.patch.object(scan_needed, "online", side_effect=AssertionError):
            code, msg = scan_needed.verdict()
            self.assertEqual(code, 1)
            self.assertNotIn("今天已经扫过", msg)
        # 有成功、断日、停用失败都不能照搬旧结论。
        rows[2]["state"] = "ok"
        self.assertNotIn("连续 4 天", coverage_check.coverage(led, cfg, now, rows)["note"])
        led["halted"]["wechat"]["automation_disabled"] = False
        note = coverage_check.coverage(led, cfg, now, rows[:2] + rows[-1:])["note"]
        self.assertNotIn("连续 4 天", note)
        self.assertNotIn("曾停用", note)
        for key in groups:
            led["wechat_cursor"][key] = now.isoformat()
        rows.append({"source": "wechat", "state": "ok", "finished": now.isoformat()})
        self.assertTrue(coverage_check.coverage(led, cfg, now, rows)["current"])

    def test_later_partial_progress_keeps_gap_without_obsolete_restart_request(self):
        rows=self.setup_coverage({"合成甲群":"2026-12-09T07:32:00+08:00","合成乙群":"2026-12-09T07:32:00+08:00"},
                                 state="warn",reason="message_1.db 缺密钥")
        led=self.ledger()
        led["halted"]={"wechat":{"at":"2026-12-10T07:33:00+08:00","automation_disabled":True}}
        now=xlys.parse_time(self.NOW)
        partial=coverage_check.coverage(led,xlys.load_config(),now,rows)
        self.assertFalse(partial["current"])
        self.assertIn("12/9 07:32",partial["note"])
        self.assertIn("12/12 07:40",partial["note"])
        self.assertNotIn("请核对主扫描是否开启",partial["note"])
        rows[-1]["state"]="fail"
        self.assertIn("请核对主扫描是否开启",coverage_check.coverage(led,xlys.load_config(),now,rows)["note"])

    def test_partial_group_is_not_all_wechat_and_missing_cursor_is_unknown(self):
        self.setup_coverage({"合成甲群": "2026-12-12T08:00:00+08:00"})
        note = self.view()["stale_note"]
        self.assertIn("2 个微信群中，1 个缺少可核实", note)
        self.assertIn("不能判断是否读过", note)
        self.assertIn("不能代表全部微信群", note)
        self.assertNotIn("从未", note)

    def test_complete_scope_uses_oldest_cursor_not_newest(self):
        self.setup_coverage({"合成甲群": "2026-12-12T08:00:00+08:00", "合成乙群": "2026-12-09T07:32:00+08:00"})
        self.assertIn("最早的已确认读取进度是 12/9 07:32", self.view()["stale_note"])

    def test_complete_current_scope_has_no_warning(self):
        self.setup_coverage({"合成甲群": "2026-12-12T08:00:00+08:00", "合成乙群": "2026-12-12T07:32:00+08:00"})
        self.assertFalse(self.view()["stale_scan"])
        self.assertIsNone(self.view()["stale_note"])

    def test_missing_decryption_key_is_not_permission_or_never_read(self):
        self.setup_coverage({}, state="fail", reason="missing key for message database")
        note = self.view()["stale_note"]
        self.assertIn("密钥缺失", note)
        self.assertNotIn("系统权限不足", note)
        self.assertNotIn("从未", note)

    def test_unconfigured_scope_does_not_promote_one_cursor_to_all(self):
        self.setup_coverage({"合成甲群": "2026-12-12T08:00:00+08:00"})
        self.write_config(automation_id="launchd", wechat={"tiers": {}})
        note = self.view()["stale_note"]
        self.assertIn("应读范围未配置", note)
        self.assertIn("最近一处读取进度是 12/12 08:00", note)
        self.assertIn("不能代表全部微信群", note)

    def test_ambiguous_short_names_and_future_cursors_do_not_count(self):
        self.setup_coverage({"合成甲群一": self.NOW, "合成甲群二": self.NOW, "合成乙群": "2026-12-13T07:32:00+08:00"})
        self.assertIn("2 个缺少可核实", self.view()["stale_note"])
        self.assertEqual(len(coverage_check.behind()), 2)

    def test_one_cursor_cannot_cover_two_configured_groups(self):
        self.setup_coverage({"合成甲群一": self.NOW}, groups=["合成甲群一", "合成甲群"])
        self.assertIn("1 个缺少可核实", self.view()["stale_note"])
        self.assertEqual(len(coverage_check.behind()), 1)

    def test_api_text_phone_and_push_share_the_same_warning(self):
        rows = self.setup_coverage({"合成甲群": "2026-12-09T07:32:00+08:00"}, state="fail", reason="PermissionError")
        b = self.view()
        self.assertIn(b["stale_note"], duty.render_text(b=b))
        with mock.patch.object(snapshot, "chaoxi_week", return_value={"ok": True}):
            self.assertEqual(snapshot.build_view()["stale_note"], b["stale_note"])
        b["groups"][0]["items"] = [{"id": "fake", "title": "合成事项", "when": "今天", "overdue": False, "due": self.NOW}]
        b["counts"]["you"] = 1
        self.assertIn(b["stale_note"], push.render(b))
        source = next(s for s in xlys.source_status(rows, xlys.load_config()) if s["id"] == "wechat")
        self.assertIn("12/9 07:32", source["note"])
        self.assertIn("缺少可核实", source["note"])
        self.assertEqual(source["state"], "fail")
        self.assertTrue(source["scan_failed"])
        self.assertIsNone(source["coverage_at"])
        self.assertIsNone(source["age_hours"])
        self.assertNotIn("超过一天没读到", push.render(b))

    def test_unknown_cursor_cli_does_not_claim_never_read(self):
        self.setup_coverage({})
        with mock.patch("sys.stdout") as output:
            coverage_check.main()
        text = "".join(str(c.args[0]) for c in output.write.call_args_list)
        self.assertIn("不能判断是否读过", text)
        self.assertNotIn("从未读到", text)

    def test_partial_source_even_with_fresh_cursors(self):
        rows = self.setup_coverage({"合成甲群": self.NOW, "合成乙群": self.NOW})
        for fields, expected in [
            ({"state": "warn", "note": "部分消息分片缺失"}, "分片"),
            ({"missing_key_shards": [2]}, "密钥"),
            ({"coverage": {"missing_key_shards": ["a"]}}, "密钥"),
            ({"coverage": "partial"}, "不完整"),
            ({"state": "warn"}, "不完整"),
            ({"freshness_warning": "合成原始内容"}, "时效"),
            ({"state": "off"}, "未读取"),
            ({"finished": "2026-12-12"}, "时间"),
            ({"finished": "2026-12-12T12:00:00+08:00"}, "时间"),
        ]:
            with self.subTest(fields=fields):
                (self.data / "scanlog.jsonl").write_text(json.dumps({**rows[0], **fields}))
                b = self.view()
                self.assertTrue(b["stale_scan"])
                self.assertIn(expected, b["stale_note"])
                self.assertNotIn("合成原始内容", b["stale_note"])
                self.assertEqual(duty.build_duty()["stale_note"], b["stale_note"])
        (self.data / "scanlog.jsonl").unlink()
        self.assertIn("没有微信扫描记录", self.view()["stale_note"])

    def test_bad_dates_and_oldest_age(self):
        for stamp in ("2026-12-12", "2026-12-12T16:00:00+08:00", 123, "bad"):
            with self.subTest(stamp=stamp):
                self.setup_coverage({"合成甲群": stamp, "合成乙群": self.NOW}, generated=stamp)
                b = self.view()
                self.assertIsNone(b["scan_at"])
                self.assertIn("1 个缺少可核实", b["stale_note"])
        self.setup_coverage({"合成甲群": "2026-12-11T18:00:00Z", "合成乙群": "2026-12-12 04:00"})
        self.assertFalse(self.view()["stale_scan"])
        self.setup_coverage({"合成甲群": "2026-12-09T09:00:00+08:00", "合成乙群": self.NOW})
        d = duty.build_duty()
        wx = next(s for s in d["sources"] if s["id"] == "wechat")
        self.assertEqual(wx["state"], "fail")
        self.assertEqual(wx["coverage_at"], "2026-12-09T09:00:00+08:00")
        self.assertNotIn("各来源至少读到", duty.render_text(d))

    def test_exact_name_has_priority_and_short_names_cannot_share(self):
        self.setup_coverage({"合成甲群一": self.NOW}, groups=["合成甲群", "合成甲群一"])
        self.assertEqual([r["group"] for r in coverage_check.behind()], ["合成甲群"])
        self.setup_coverage({"合成甲群": self.NOW}, groups=["合成甲群一", "合成甲群二"])
        self.assertEqual(len(coverage_check.behind()), 2)

    def test_failure_is_not_a_new_read_or_a_permission_diagnosis(self):
        self.setup_coverage({}, state="fail", reason="missing key")
        d = duty.build_duty()
        self.assertFalse(d["stale"])
        self.assertNotIn("07:40", d["scanned"])
        self.assertNotIn("微信", "".join(push.source_gaps()))
        self.assertNotIn("权限", d["stale_note"])
        with mock.patch("sys.stdout"):
            self.assertEqual(coverage_check.main(), 1)
        self.write_config(sources={"wechat": False})
        self.assertFalse(self.view()["stale_scan"])

    def test_recovery_and_empty_shard_list_are_not_failures(self):
        self.setup_coverage({"合成甲群": self.NOW, "合成乙群": self.NOW}, state="fail", reason="missing key")
        self.assertTrue(self.view()["stale_scan"])
        xlys.append_jsonl(self.data / "scanlog.jsonl", {"source": "wechat", "state": "ok",
                         "finished": self.NOW, "missing_key_shards": [], "note": "missing_key_shards=0"})
        self.assertFalse(self.view()["stale_scan"])
        with mock.patch("sys.stdout"):
            self.assertEqual(coverage_check.main(), 0)

    def test_old_cursor_and_missing_group_have_different_meanings(self):
        self.setup_coverage({"合成甲群": "2026-12-09T07:32:00+08:00"})
        wx = next(s for s in duty.build_duty()["sources"] if s["id"] == "wechat")
        self.assertIsNone(wx["coverage_at"])
        self.assertIn("1 个缺少可核实", wx["note"])
        self.assertIn("12/9 07:32", wx["note"])
        self.assertFalse(wx["scan_failed"])

    def test_timestamp_boundary_and_disabled_scope(self):
        now = xlys.parse_time("2026-12-12T21:00:00+08:00")
        cfg = {"wechat": {"tiers": {"自己读": ["合成群"], "只要变更与点名": ["合成群"]}}}
        for hour, expected in [(9, True), (8, False)]:
            stamp = f"2026-12-12T{hour:02d}:00:00+08:00"
            report = coverage_check.coverage({"wechat_cursor": {"合成群": stamp}}, cfg, now,
                                             [{"source": "wechat", "state": "ok", "finished": self.NOW}])
            self.assertEqual(len(report["groups"]), 1)
            self.assertEqual(report["current"], expected)
        self.write_config(sources={"wechat": False})
        with mock.patch("sys.stdout"):
            self.assertEqual(coverage_check.main(), 0)

    def test_two_day_old_brief_does_not_date_wechat_or_count_failed_days(self):
        self.setup_coverage({"合成甲群": "2026-12-08T21:30:00+08:00", "合成乙群": self.NOW},
                            generated="2026-12-10T07:40:00+08:00", state="fail")
        note = self.view()["stale_note"]
        self.assertIn("12/10 07:40", note)
        self.assertIn("12/8 21:30", note)
        self.assertNotIn("2 天", note)
        self.assertNotIn("之后的微信", note)

    def test_minutes_network_failure_and_wechat_are_independent(self):
        self.setup_coverage({}, state="fail", reason="PermissionError")
        path = self.data / "scanlog.jsonl"
        xlys.append_jsonl(path, {"source":"minutes","finished":"2026-12-11T21:10:00+08:00","state":"ok"})
        xlys.append_jsonl(path, {"source":"minutes","finished":self.NOW,"state":"fail",
                                 "note":"返回不是 JSON（exit 4）：dial tcp synthetic.invalid"})
        note = self.view()["stale_note"]
        self.assertIn("网络", note)
        self.assertIn("权限", note)
        self.assertIn("12/11 21:10", note)
        self.assertNotIn("不是 JSON",note)
        self.assertNotIn("synthetic.invalid",note)
        self.assertEqual(note.count("录音"),1)
        xlys.append_jsonl(path, {"source":"minutes","finished":self.NOW,"state":"ok","range":"合成 · 50 段"})
        self.assertIn("可能没查全",self.view()["stale_note"])
        xlys.append_jsonl(path, {"source":"minutes","finished":self.NOW,"state":"ok","range":"合成 · 50 段","window_checked":True})
        after=self.view()["stale_note"]
        self.assertIn("权限", after)
        self.assertNotIn("录音", after)
