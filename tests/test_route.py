import contextlib, io, json, os
from helpers import Env
import app, merge, route, xlys

# NOW = 2026-11-09 09:00（周一）
ITEMS = [
    {"source": "wechat", "source_ref": "课程群·11/4 20:25·老师", "quote": "补交截止 11/9 24:00", "title": "实验报告补交", "type": "due",
     "dom": "学校", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "通知"},
    {"source": "wechat", "source_ref": "班级群·11/9 08:00·班长", "quote": "补办学生证", "title": "补办学生证", "type": "do",
     "dom": "学校", "due": "2026-11-10", "whose": "mine", "confidence": 0.9, "reason": "通知"},
]


class RouteTests(Env):
    def setUp(self):
        super().setUp()
        self.cand_file("20261109-085000.json", ITEMS, scans=[{"source": "wechat", "state": "ok", "range": "合成", "read": "2 条", "found": 2, "note": "合成"}])
        merge.main([])
        self.ids = {v["title"]: k for k, v in self.ledger()["items"].items()}
        adv = self.data / "advance"; adv.mkdir()
        self.draft = adv / "邮件草稿.md"; self.draft.write_text("老师您好", encoding="utf-8")

    def step(self, **kw):
        s = {"id": "S1", "order": 1, "kind": "do", "title": "把实验报告补交邮件发出去", "how": "核对一句后从学校邮箱发出", "minutes": 5,
             "slot": {"kind": "before", "label": "出门前"}, "deadline": "2026-11-09T23:59:00+08:00", "why_here": "回来就过点了",
             "options": None, "prepared": str(self.draft), "item_ids": [self.ids["实验报告补交"]], "confidence": "sure", "source": "课程群"}
        s.update(kw); return s

    def write(self, steps, day="20261109", **extra):
        d = self.data / "route"; d.mkdir(exist_ok=True)
        r = {"date": f"{day[:4]}-{day[4:6]}-{day[6:]}", "generated": self.NOW, "by": "ai", "steps": steps,
             "anchors": [{"order": 0, "time": "11:30", "title": "出发"}], "said": ["11 点半坐车"], **extra}
        (d / f"{day}.json").write_text(json.dumps(r, ensure_ascii=False))
        return r

    def test_next_step_is_first_open_one_and_carries_time_left(self):
        self.write([self.step(), self.step(id="S2", order=2, kind="confirm", title="学生证：你需要补办吗？", how="", prepared=None,
                                         options=[{"label": "不需要", "status": "skip"}, {"label": "需要", "status": "open"}],
                                         item_ids=[self.ids["补办学生证"]], deadline=None, slot={"kind": "gap", "label": "等 AI 的空档"})])
        b = route.build()
        self.assertTrue(b["ok"]); self.assertEqual(b["errors"], [])
        self.assertEqual(b["next"], "S1")
        self.assertEqual(b["steps"][0]["left_minutes"], 899)         # 09:00 → 23:59
        self.assertEqual(b["steps"][0]["prepared_name"], "邮件草稿.md")

    def test_date_only_is_not_a_midnight_deadline(self):
        self.write([self.step(deadline="2026-11-09")])
        step = route.build()["steps"][0]
        self.assertIsNone(step.get("left_minutes"))
        self.assertFalse(step["overdue"])

    def test_marking_a_step_done_closes_the_ledger_item_and_moves_on(self):
        self.write([self.step(), self.step(id="S2", order=2, title="另一站", item_ids=[], prepared=None)])
        b = route.mark("S1", "done")
        self.assertEqual((b["steps"][0]["status"], b["next"], b["open"]), ("done", "S2", 1))
        self.assertIn(self.ids["实验报告补交"], app.load_state()["done"])
        b = route.mark("S1", "open")                                  # 点错了可以恢复，总账里那条也一起恢复
        self.assertEqual((b["steps"][0]["status"], b["next"]), ("open", "S1"))
        self.assertNotIn(self.ids["实验报告补交"], app.load_state()["done"])

    def test_answering_no_skips_without_counting_as_done(self):
        self.write([self.step(id="S2", kind="confirm", title="学生证：你需要补办吗？", how="", prepared=None, deadline=None,
                              options=[{"label": "不需要", "status": "skip"}], item_ids=[self.ids["补办学生证"]])])
        b = route.mark("S2", "skip", "不需要")
        self.assertEqual((b["steps"][0]["status"], b["steps"][0]["answer"], b["next"]), ("skip", "不需要", None))
        st = app.load_state()
        self.assertIn(self.ids["补办学生证"], st["skip"]); self.assertNotIn(self.ids["补办学生证"], st["done"])

    def test_done_elsewhere_shows_as_done_here(self):
        self.write([self.step()])
        app.apply_action(self.ids["实验报告补交"], "done", None)       # 他在别的视图里勾掉了
        self.assertEqual(route.build()["steps"][0]["status"], "done")

    def test_unlinked_step_reports_scope_even_if_yesterdays_title_matches(self):
        self.write([self.step(id="R3", item_ids=list(self.ids.values()))], "20261108")
        self.write([self.step(id="S5", item_ids=[]), self.step(id="S6", title="去散步", item_ids=[])])
        for status in ("done", "open", "skip"):
            b = route.mark("S5", status)
            self.assertEqual(b["steps"][0]["status"], status)
            self.assertIn("同名", b["steps"][0]["link_note"])
            self.assertIn("只记路线", b["steps"][1]["link_note"])
            self.assertNotIn("同名", b["steps"][1]["link_note"])
            self.assertFalse(app.load_state()["done"] or app.load_state()["skip"])
        self.assertEqual(route.context()["yesterday_route"][0]["item_ids"], list(self.ids.values()))

    def test_unknown_link_cannot_disappear_or_be_hidden_by_old_mark(self):
        iid = next(iter(self.ids.values()))
        self.write([self.step(item_ids=[iid, "missing"])])
        xlys.write_json(self.data / "route/20261109.marks.json", {"S1": {"status": "done"}})
        with self.assertRaises(app.ActionError):
            route.mark("S1", "skip")
        self.assertFalse(app.load_state()["skip"])
        app.apply_action(iid, "done", None)
        b = route.build()
        self.assertEqual(b["next"], "S1")
        self.assertTrue(b["errors"])
        with self.assertRaises(app.ActionError):
            route.mark("S1", "open")
        self.assertIn(iid, app.load_state()["done"])

    def test_bundle_with_extra_completed_item_cannot_mark_or_reopen(self):
        ids = list(self.ids.values())
        st = app.load_state()
        st["added"]["extra"] = {"id": "extra", "source": "manual", "title": "旧清单", "type": "do", "src_done": True}
        app.save_state(st)
        xlys.write_json(self.data / "duty-notes.json", {"generated": self.NOW, "bundles": [{"id": "B-test", "ids": ids}]})
        self.write([self.step(item_ids=ids + ["extra"])])
        for status in ("done", "skip", "open"):
            with self.assertRaisesRegex(app.ActionError, "分组"):
                route.mark("S1", status)
        self.assertEqual(app.load_state(), st)
        self.write([self.step(item_ids=ids + ["extra"]), self.step(id="S2", item_ids=[])])
        self.assertEqual(route.build()["next"], "S2")
        self.write([self.step(item_ids=ids)])
        self.assertEqual(route.mark("S1", "done")["open"], 0)

    def test_reopen_only_undoes_this_steps_changes_and_open_answer_does_not_reopen(self):
        a, b = self.ids.values()
        self.write([self.step(item_ids=[a, b])])
        app.apply_action(a, "done", None)
        route.mark("S1", "open", "再想想")
        self.assertIn(a, app.load_state()["done"])
        route.mark("S1", "skip")
        route.mark("S1", "open")
        self.assertIn(a, app.load_state()["done"])
        self.assertNotIn(b, app.load_state()["skip"])
        route.mark("S1", "done")
        app.apply_action(b, "reopen", None)
        self.assertEqual(route.build()["next"], "S1")

    def test_route_and_menu_roll_back_a_partial_write_and_surface_failure(self):
        from unittest import mock
        import brief
        ids = list(self.ids.values())
        self.write([self.step(item_ids=ids)])
        xlys.write_json(self.data / "duty-notes.json", {"generated": self.NOW, "bundles": [{"id": "B-test", "ids": ids}]})
        real = app.apply_action
        def fail_second(iid, action, payload):
            if iid == ids[1]:
                raise app.ChaoxiError("合成故障")
            return real(iid, action, payload)
        for status in ("done", "skip"):
            for action, key in ((route.mark, "S1"), (brief.act, "B-test")):
                with mock.patch.object(app, "apply_action", side_effect=fail_second):
                    with self.assertRaisesRegex(app.ChaoxiError, "已撤回"):
                        action(key, status)
                self.assertEqual(route.build()["next"], "S1")
                self.assertFalse(route.load_marks(route.day_of()))
                self.assertFalse(app.load_state()["done"] or app.load_state()["skip"])
                self.assertFalse(app.load_undo())

    def test_duplicate_steps_and_malformed_links_cannot_mark_any_item(self):
        a, b = self.ids.values()
        for steps in ([self.step(item_ids=[a]), self.step(item_ids=[b])],
                      [self.step(item_ids=[a, a])], [self.step(item_ids=a)], [self.step(item_ids=None)]):
            self.write(steps)
            with self.assertRaises(app.ActionError):
                route.mark("S1", "done")
            self.assertFalse(app.load_state()["done"])
            self.assertFalse(route.load_marks(route.day_of()))

    def test_changed_target_and_rollback_failure_are_not_success(self):
        from unittest import mock
        a, b = self.ids.values()
        self.write([self.step(item_ids=[a, b])])
        with self.assertRaisesRegex(app.ActionError, "刷新"):
            route.mark("S1", "done", expected=["2026-11-09", self.NOW, [a]])
        self.assertFalse(app.load_state()["done"])
        real = app.apply_action
        def fail_second(iid, action, payload):
            if iid == b:
                raise app.ChaoxiError("合成故障")
            return real(iid, action, payload)
        with mock.patch.object(app, "apply_action", side_effect=fail_second), mock.patch.object(
                app, "undo", side_effect=app.ChaoxiError("合成撤回失败")):
            with self.assertRaisesRegex(app.ActionError, "1 条未能撤回"):
                route.mark("S1", "done")
        self.assertEqual(set(app.load_state()["done"]), {a})
        self.assertEqual(route.build()["open"], 1)
        self.assertFalse(route.load_marks(route.day_of()))

    def test_old_failed_mark_does_not_claim_completion_to_next_day(self):
        self.write([self.step(item_ids=list(self.ids.values()))], "20261108")
        xlys.write_json(self.data / "route/20261108.marks.json", {"S1": {"status": "done"}})
        self.assertEqual(route.context()["yesterday_route"][0]["status"], "open")

    def test_validate_rejects_what_would_mislead_him(self):
        bad = self.write([self.step(how=""), self.step(id="S1", title="明天 12:00 前填表"),
                          self.step(id="S3", kind="decide", options=None), self.step(id="S4", prepared="/no/such/file.md"),
                          self.step(id="S5", slot={"kind": "14:00", "label": ""}), self.step(id="S6", why_here="")])
        errs = "\n".join(route.validate(bad))
        for needle in ("必须写 how", "id 缺失或重复", "绝对日期", "必须给 options", "文件不存在", "slot 要有", "缺 why_here"):
            self.assertIn(needle, errs)
        self.assertEqual(route.validate(self.write([self.step()])), [])
        self.assertIn("超过 8 个", "\n".join(route.validate(self.write([self.step(id=f"S{i}") for i in range(9)]))))

    def test_generated_must_come_from_the_real_clock(self):
        # 合成：07:50 落盘，文件里却写 08:05；还有 07:32 落盘写 07:45 的同类情况
        for now, gen in (("07:50", "08:05"), ("07:32", "07:45")):
            os.environ["XLYS_NOW"] = f"2026-11-09T{now}:00+08:00"
            raw = f"2026-11-09T{gen}:00+08:00"
            self.write([self.step(), self.step(id="S2", order=2, title="另一站", item_ids=[], prepared=None)], generated=raw)
            path = self.data / "route/20261109.json"; before = path.read_bytes()
            errs = "\n".join(route.validate(route.load()))
            self.assertIn("晚于现在", errs); self.assertIn("python3 scripts/route.py now", errs)
            self.assertEqual(route.main(["validate"]), 1); self.assertEqual(route.main(["today-ok"]), 1)
            b = route.build()
            self.assertIsNone(b["age_hours"])                              # 不再出负数
            self.assertEqual(b["generated"], raw)                          # 防并发用的原串不改写
            self.assertEqual(path.read_bytes(), before)                    # 校验不动文件
            b = route.mark("S1", "done", expected=[b["route_day"], raw, b["steps"][0]["item_ids"]])
            self.assertEqual(b["steps"][0]["status"], "done")              # 其他站照常能勾
            route.mark("S1", "open")
        os.environ["XLYS_NOW"] = "2026-11-09T08:10:00+08:00"              # 时间到了就是正常记录
        self.assertEqual(route.validate(route.load()), [])
        self.assertEqual(route.build()["age_hours"], 0.4)          # 08:10 − 07:45
        self.assertEqual(route.main(["today-ok"]), 0)
        out = io.StringIO()                                            # 提示里让 AI 照抄的那条命令
        with contextlib.redirect_stdout(out): route.main(["now"])
        self.assertEqual(out.getvalue().strip(), "2026-11-09T08:10:00+08:00")
        self.assertEqual(route.validate(self.write([self.step()], generated=out.getvalue().strip())), [])

    def test_generated_timezones_formats_and_cross_day(self):
        os.environ["XLYS_NOW"] = "2026-11-09T07:50:00+08:00"
        for gen in ("2026-11-08T23:50:00Z", "2026-11-09T07:50:00+0800", "2026-11-09T07:49", "2026-11-09 07:40:00", "2026-11-09T00:30:00+01:00"):
            self.assertEqual(route.validate(self.write([self.step()], generated=gen)), [], gen)
        for gen in ("2026-11-09T00:05:00Z", "2026-11-09T01:00:00+01:00"):      # 换成北京时间都晚于 07:50
            self.assertIn("晚于现在", "\n".join(route.validate(self.write([self.step()], generated=gen))), gen)
        for gen in ("2026-11-09", "08:05", "2026-13-09T08:05:00+08:00", "2026-11-09T25:00", None, 1731110700):
            errs = "\n".join(route.validate(self.write([self.step()], generated=gen)))
            self.assertIn("不是带时分的合法时间", errs, gen)
            self.assertIsNone(route.build()["age_hours"])
        # 跨日回看：昨天的路线在凌晨和第二天都照常可看、不报时间错
        os.remove(self.data / "route/20261109.json")
        self.write([self.step()], "20261108", generated="2026-11-08T07:40:00+08:00")
        os.environ["XLYS_NOW"] = "2026-11-09T02:30:00+08:00"
        b = route.build()
        self.assertEqual((b["day"], b["stale_from"], b["errors"]), ("2026-11-08", None, []))
        os.environ["XLYS_NOW"] = "2026-11-09T10:30:00+08:00"
        b = route.build()
        self.assertEqual((b["stale_from"], b["errors"], b["age_hours"]), ("2026-11-08", [], 26.8))

    def test_before_5am_still_belongs_to_the_previous_day(self):
        self.write([self.step()])
        os.environ["XLYS_NOW"] = "2026-11-10T02:30:00+08:00"          # 凌晨 2 点半：还是 11/9 这一天
        b = route.build()
        self.assertEqual((b["day"], b["stale_from"]), ("2026-11-09", None))
        os.environ["XLYS_NOW"] = "2026-11-10T10:30:00+08:00"          # 第二天上午，今天的还没生成：拿昨天的，并明说
        b = route.build()
        self.assertEqual((b["day"], b["stale_from"]), ("2026-11-10", "2026-11-09"))
        self.assertIn("2026-11-09 的路线", route.render_text(b))
        self.assertEqual(route.main(["today-ok"]), 1)

    def test_no_route_yet_is_said_plainly(self):
        b = route.build()
        self.assertFalse(b["ok"]); self.assertEqual(route.main(["today-ok"]), 1)

    def test_artifact_stays_inside_advance_dir(self):
        outside = self.tmp / "x.md"; outside.write_text("秘密")
        self.write([self.step(), self.step(id="S2", prepared=str(outside))])
        self.assertEqual(route.artifact("S1")["text"], "老师您好")
        with self.assertRaises(app.ActionError): route.artifact("S2")

    def test_context_gives_ai_yesterday_and_open_items(self):
        self.write([self.step()]); route.mark("S1", "done")
        os.environ["XLYS_NOW"] = "2026-11-10T10:00:00+08:00"
        c = route.context()
        self.assertEqual(c["today"], "2026-11-10")
        self.assertEqual(c["yesterday_route"][0]["status"], "done")
        self.assertEqual([i["title"] for i in c["open_items"]], ["补办学生证"])
        self.assertTrue(c["route_file"].endswith("route/20261110.json"))
