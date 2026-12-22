"""精简简报、自动了结、一键交给 AI。全部合成数据；派单只走 fake 运行器。"""
import json, os, subprocess, sys, threading, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from helpers import Env, FAKES, ROOT
import app, brief, dispatch, duty, merge, settle, serve, writeback

# NOW = 2026-11-09 09:00；下一次交接 = 11/10 07:30
ITEMS = [
    {"source": "wechat", "source_ref": "班级群·11/8 08:00·老师", "quote": "今天 17:00 前交作业照片", "title": "交手写作业", "type": "due",
     "dom": "学校", "due": "2026-11-09", "due_note": "17:00 前交", "whose": "mine", "confidence": 0.9, "reason": "@所有人"},
    {"source": "wechat", "source_ref": "班级群·11/8 08:10·老师", "quote": "今天去教务处签字", "title": "教务处签字", "type": "due",
     "dom": "学校", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "点名"},
    {"source": "assistant", "source_ref": "待决·1", "quote": "要不要申请三好学生", "title": "拍板：要不要申请三好学生", "type": "decide",
     "dom": "AI", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "待决"},
    {"source": "wechat", "source_ref": "课程群·11/8 09:00·助教", "quote": "我周一统一回复", "title": "等助教回复实验分组", "type": "wait",
     "dom": "学校", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "他问的"},
    {"source": "wechat", "source_ref": "课程群·11/8 09:10·老师", "quote": "课程论文今天交", "title": "写课程论文", "type": "due",
     "dom": "学校", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "@所有人"},
    {"source": "wechat", "source_ref": "社团群·11/8 10:00·社长", "quote": "周日活动报名", "title": "社团活动报名", "type": "due",
     "dom": "个人", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "点名"},
    {"source": "wechat", "source_ref": "社团群·11/8 10:05·社长", "quote": "活动交 20 元", "title": "社团活动交钱", "type": "due",
     "dom": "个人", "due": "2026-11-09", "whose": "mine", "confidence": 0.9, "reason": "点名"},
]
CONTRACT_TOP = {"ok", "generated", "scan_at", "stale_scan", "stale_note", "rescan", "chaoxi", "setup", "study", "handover", "headline", "counts", "next", "groups"}
CONTRACT_ITEM = {"id", "title", "dom", "when", "due", "overdue", "did", "you", "blocked", "artifact", "evidence", "actions", "dispatch", "scheduled"}
CONTRACT_DISPATCH = {"status", "started", "finished", "result_path", "session", "error"}
GROUP_KEYS = ["you", "say", "ai", "wait", "stale", "settled"]


class BriefEnv(Env):
    def setUp(self):
        super().setUp()
        self.write_config(wechat={"tiers": {"自己读": ["合成群"]}})
        self.cand_file("20261109-085000.json", ITEMS,
                       scans=[{"source": "wechat", "state": "ok", "range": "合成", "read": "7 条", "found": 7, "note": "合成"}],
                       wechat_cursor={"合成群": self.NOW})
        merge.main([])
        self.ids = {v["title"]: k for k, v in self.ledger()["items"].items()}
        self._denv = {k: os.environ.get(k) for k in ("XLYS_DISPATCH_FAKE", "FAKE_AGENT_LOG", "FAKE_AGENT_FAIL", "XLYS_BRIEF_NO_WRITE")}
        for k in self._denv:
            os.environ.pop(k, None)
        self.notes()

    def tearDown(self):
        for k, v in self._denv.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
        super().tearDown()

    def notes(self, generated=None, **over):
        i = self.ids
        adv = {
            i["交手写作业"]: {"did": "11/9 08:40 你在班级群发了作业照片，老师回“收到”", "you": "点完成就行。", "artifact": None, "blocked": None, "time": "17:00"},
            i["教务处签字"]: {"did": "教务处 9:00–11:00 开门", "you": "带学生证去教务处 302 签字", "artifact": None, "blocked": None, "time": None},
            i["等助教回复实验分组"]: {"did": "你 11/8 问过助教", "you": "什么都不用做，等助教周一回复。", "artifact": None, "blocked": None, "time": None},
            i["写课程论文"]: {"did": "题目和格式要求在课程群 11/8 09:10", "you": "把题目交给 Codex 写初稿，你看一遍再交", "artifact": None, "blocked": None, "time": "23:00"},
            "B-shetuan": {"did": "社长 11/9 08:30 说活动取消", "you": "点完成就行。", "artifact": None, "blocked": None, "time": None,
                          "settle": {"kind": "moot", "evidence": "社团群 11/9 08:30 社长：“周日活动取消，钱不用交了”",
                                     "ids": [i["社团活动报名"], i["社团活动交钱"]]}},
        }
        adv.update(over.pop("advance", {}))
        body = {"generated": generated or self.NOW, "by": "ai", "advance": adv, "fresh": [],
                "bundles": [{"id": "B-shetuan", "title": "社团活动报名 + 交钱", "dom": "个人", "ids": [i["社团活动报名"], i["社团活动交钱"]], "due": "2026-11-09"}]}
        body.update(over)
        (self.data / "duty-notes.json").write_text(json.dumps(body, ensure_ascii=False))

    def groups(self, b=None):
        b = b or brief.build(write_latest=False)
        return {g["key"]: [x["title"] for x in g["items"]] for g in b["groups"]}

    def state(self):
        return json.loads((self.data / "state.json").read_text())


class SettleTests(BriefEnv):
    def test_fallback_rules(self):
        d = settle.decide
        for you in ("点完成就行。", "点完成", "点完成就行", " 点完成 就行 。", "点完成."):
            self.assertEqual(d({"you": you, "did": "证据"})["kind"], "done", you)
        for you in ("已经错过，点完成就行。", "点完成；11/17 前退房", "看过了就点完成。", "点完成就行；有后续组长会说。"):
            self.assertIsNone(d({"you": you, "did": "证据"}), you)
        self.assertIsNone(d({"you": "点完成就行。", "did": ""}), "没有证据就不兜底")
        self.assertIsNone(d({"you": "点完成就行。", "did": "证据", "settle": None}), "AI 明确写了 settle=null，以它为准")
        self.assertIsNone(d({"settle": {"kind": "done", "evidence": " "}}), "空证据不算")
        self.assertIsNone(d({"settle": {"kind": "maybe", "evidence": "x"}}))
        self.assertEqual(d({"settle": {"kind": "moot", "evidence": "活动取消"}})["evidence"], "活动取消")
        g = lambda title, you=None, actor=None: brief.group_of({"title": title, "advance": {"you": you, **({"actor": actor} if actor else {})}})
        self.assertEqual(g("x", "什么都不用做，等她处理完"), "wait")
        self.assertEqual(g("拍板：要不要", None), "say")
        self.assertEqual(g("x", "把照片交给 Claude / Codex，让它写"), "ai")
        self.assertEqual(g("x", "交给Codex做完再交"), "ai")
        self.assertEqual(g("x", "有空让 Claude 读一遍"), "ai")
        self.assertEqual(g("x", "去教务处签字"), "you")
        self.assertEqual(brief.group_of({"title": "没有推进", "advance": None}), "you")
        self.assertEqual(g("x", "什么都不用做", actor="say"), "say", "AI 写的 actor 优先")

    def test_dry_run_writes_nothing(self):
        def snap():
            return {str(p): p.read_bytes() for p in self.data.rglob("*") if p.is_file()}
        before = snap()
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            settle.main(["--dry-run"])
        self.assertEqual(snap(), before)
        out = buf.getvalue()
        self.assertIn("交手写作业", out); self.assertIn("老师回“收到”", out)
        self.assertIn("社团活动报名 + 交钱", out); self.assertIn("钱不用交了", out)
        self.assertIn("共 2 件", out)

    def test_apply_twice_second_is_noop_and_bundle_lands_on_members(self):
        rows = settle.apply()
        self.assertEqual(sorted(r["id"] for r in rows), sorted([self.ids["交手写作业"], "B-shetuan"]))
        st1 = self.state(); undo1 = len(app.load_undo())
        self.assertEqual(set(st1["auto"]), {self.ids["交手写作业"], self.ids["社团活动报名"], self.ids["社团活动交钱"]})
        self.assertEqual(st1["auto"][self.ids["社团活动交钱"]]["via"], "B-shetuan")
        self.assertEqual(st1["auto"][self.ids["社团活动交钱"]]["kind"], "moot")
        self.assertEqual(settle.apply(), [])
        self.assertEqual(self.state(), st1)
        self.assertEqual(len(app.load_undo()), undo1)
        self.assertEqual(undo1, 1)
        # 自动了结不写朝夕、不动总账
        self.assertFalse(any(c["mode"] == "--change" for c in self.cx()["calls"]))
        self.assertNotIn("auto", json.dumps(self.ledger()["items"][self.ids["交手写作业"]]))

    def test_reopen_then_apply_never_settles_again(self):
        settle.apply()
        b = brief.act("B-shetuan", "reopen")
        self.assertIn("社团活动报名 + 交钱", self.groups(b)["you"])
        self.assertNotIn("社团活动报名 + 交钱", self.groups(b)["settled"])
        st = self.state()
        self.assertIn(self.ids["社团活动报名"], st["kept"])
        self.assertEqual(settle.apply(), [])
        self.assertEqual(settle.plan(), [])
        self.assertIn("社团活动报名 + 交钱", self.groups()["you"])
        # 撤销这次 reopen：回到已了结
        app.undo()
        self.assertIn("社团活动报名 + 交钱", self.groups()["settled"])

    def test_undo_of_an_auto_round_also_keeps_them(self):
        settle.apply()
        app.undo()
        st = self.state()
        self.assertEqual(st["auto"], {})
        self.assertIn(self.ids["交手写作业"], st["kept"])
        self.assertEqual(settle.apply(), [])
        self.assertIn("交手写作业", self.groups()["you"])

    def test_auto_settled_shows_as_done_on_the_old_pages(self):
        settle.apply()
        d = duty.build_duty()
        e = next(x for x in d["need"] if x["title"] == "交手写作业")
        self.assertTrue(e["done"])
        self.assertNotIn("交手写作业", "\n".join(duty.render_text(d).split("已替你结掉")[0:1]))
        v = app.build_view()
        self.assertIn(self.ids["交手写作业"], v["S"]["done"])

    def test_click_during_auto_refresh_still_runs_in_full(self):
        """他点 ↻ 时后台正好在自动读朝夕：等它读完，再把他点的那一轮完整跑一遍（含自动了结）。"""
        import threading, time
        from unittest import mock
        import settle
        gate, seen = threading.Event(), []

        def fake_run(cmd, **kw):
            seen.append(cmd[-1]); gate.wait(5)
            return mock.Mock(stdout="", stderr="", returncode=0)

        with mock.patch.object(app.subprocess, "run", fake_run), mock.patch.object(settle, "apply", return_value=[]) as ap:
            app.start_refresh(only="chaoxi")
            app.start_refresh(settle_after=True)
            app.start_refresh(settle_after=True)      # 连点不会排起队
            gate.set()
            for _ in range(200):
                if not app.refresh_status()["running"]: break
                time.sleep(0.02)
        self.assertFalse(app.refresh_status()["running"])
        self.assertEqual(ap.call_count, 1)
        self.assertEqual([x for x in seen if x != "--keep-going"], ["chaoxi", ",".join(app.LOCAL_SOURCES)])

    def test_refresh_runs_settle(self):
        app._run_refresh("chaoxi")                       # 自动刷新（打开页面时）不替他了结
        self.assertNotIn(self.ids["交手写作业"], app.load_state()["auto"])
        app._run_refresh("chaoxi", settle_after=True)    # 他点了刷新之后才做
        self.assertIn(self.ids["交手写作业"], self.state()["auto"])
        self.assertIn("自动了结 2 件", app.refresh_status()["out"])

    def test_writeback_records_auto_settle_once(self):
        cards = self.tmp / "cards"; (cards / "学业" / "作业").mkdir(parents=True)
        dyn = cards / "学业" / "作业" / "动态.md"; dyn.write_text("# 动态\n", encoding="utf-8")
        self.write_config(assistant={"writeback": True, "cards_root": str(cards), "card_keywords": {"学业/作业": ["手写作业"]}})
        writeback.run()   # 第一次运行只记账
        settle.apply()
        writeback.run(); writeback.run()
        lines = [l for l in dyn.read_text(encoding="utf-8").splitlines() if "已了结" in l]
        self.assertEqual(len(lines), 1, "自动了结和手动完成一样记一次，不重复追加")
        self.assertIn("交手写作业", lines[0])


class BriefTests(BriefEnv):
    def test_contract_keys(self):
        settle.apply()
        b = brief.build()
        self.assertEqual(set(b), CONTRACT_TOP)
        self.assertEqual(set(b["counts"]), set(GROUP_KEYS))
        self.assertEqual([g["key"] for g in b["groups"]], GROUP_KEYS)
        self.assertEqual([g["title"] for g in b["groups"]], ["需要你动手", "等你一句话", "AI 可以接着做", "在等别人", "过点了，待你确认", "已替你结掉"])
        self.assertTrue(b["ok"]); self.assertFalse(b["stale_scan"]); self.assertEqual(b["handover"], "明天 07:30")
        self.assertEqual(b["scan_at"], self.NOW)
        n = 0
        for g in b["groups"]:
            self.assertEqual(set(g), {"key", "title", "items"})
            self.assertEqual(b["counts"][g["key"]], len(g["items"]))
            for x in g["items"]:
                n += 1
                self.assertEqual(set(x), CONTRACT_ITEM, x["title"])
                self.assertEqual(set(x["dispatch"]), CONTRACT_DISPATCH)
                self.assertIn(x["dispatch"]["status"], ("idle", "running", "done", "failed"))
                self.assertTrue(set(x["actions"]) <= {"done", "skip", "reschedule", "dispatch", "open_artifact", "reopen"})
                self.assertIsInstance(x["overdue"], bool)
                self.assertTrue(x["scheduled"] is None or set(x["scheduled"]) == {"date", "time", "label"})
        self.assertGreater(n, 0)
        self.assertEqual(set(b["next"]), CONTRACT_ITEM)
        # 原子写一份给原生应用离线读
        self.assertEqual(json.loads((self.data / "brief-latest.json").read_text())["headline"], b["headline"])

    def test_each_open_thing_lands_in_exactly_one_group(self):
        settle.apply()
        b = brief.build(write_latest=False)
        g = self.groups(b)
        self.assertEqual(g["you"], ["教务处签字"])
        self.assertEqual(g["say"], ["拍板：要不要申请三好学生"])
        self.assertEqual(g["ai"], ["写课程论文"])
        self.assertEqual(g["wait"], ["等助教回复实验分组"])
        self.assertEqual(g["stale"], [])
        self.assertEqual(sorted(g["settled"]), sorted(["交手写作业", "社团活动报名 + 交钱"]))
        ids = [x["id"] for grp in b["groups"] for x in grp["items"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(b["headline"], "到明天 07:30 前，1 件要你动手，1 件等你一句话。")
        s = next(x for x in b["groups"][5]["items"] if x["id"] == "B-shetuan")
        self.assertIn("钱不用交了", s["evidence"]); self.assertEqual(s["actions"], ["reopen"])
        ai = b["groups"][2]["items"][0]
        self.assertIn("dispatch", ai["actions"]); self.assertIsNone(ai["evidence"])
        self.assertEqual(b["next"]["title"], "教务处签字")
        self.assertNotIn("dispatch", b["groups"][3]["items"][0]["actions"])   # 在等别人的不派单

    def test_settled_stays_seven_days(self):
        settle.apply()
        os.environ["XLYS_NOW"] = "2026-11-15T09:00:00+08:00"
        self.notes(generated="2026-11-15T07:30:00+08:00")
        self.assertIn("交手写作业", self.groups()["settled"])
        os.environ["XLYS_NOW"] = "2026-11-17T09:00:00+08:00"
        self.notes(generated="2026-11-17T07:30:00+08:00")
        self.assertNotIn("交手写作业", self.groups()["settled"])

    def test_stale_group_and_strike_all_in_one_undo(self):
        os.environ["XLYS_NOW"] = "2026-11-13T10:00:00+08:00"          # 11/9 到点，过了 4 天，期间没有新动静
        self.notes(generated="2026-11-13T07:30:00+08:00")
        b = brief.build(write_latest=False)
        self.assertEqual(sorted(self.groups(b)["stale"]), sorted(["教务处签字", "拍板：要不要申请三好学生", "等助教回复实验分组", "写课程论文", "交手写作业", "社团活动报名 + 交钱"]))
        self.assertEqual(b["headline"], "到明天 07:30 前，已收录的事项里没有必须由你处理的事。")
        self.assertIn("11/9 09:00", b["stale_note"])
        settle.apply()                                                   # 有证据的从“核不到”移到“已替你结掉”
        self.assertEqual(len(self.groups()["stale"]), 4)
        undo_n = len(app.load_undo())
        b = brief.act(None, "settle_stale_all")
        self.assertEqual(self.groups(b)["stale"], [])
        self.assertEqual(len(app.load_undo()), undo_n + 1, "整组划掉是一步撤销")
        self.assertEqual(self.state()["skip"][self.ids["教务处签字"]]["why"], "不用做了")
        app.undo()
        self.assertEqual(len(self.groups()["stale"]), 4)

    def test_new_motion_keeps_it_out_of_stale(self):
        os.environ["XLYS_NOW"] = "2026-11-13T10:00:00+08:00"
        self.notes(generated="2026-11-13T07:30:00+08:00")
        led = self.ledger()
        led["items"][self.ids["教务处签字"]]["history"] = [{"at": "2026-11-12T08:00:00+08:00", "field": "due", "old": "2026-11-08", "new": "2026-11-09"}]
        (self.data / "ledger.json").write_text(json.dumps(led, ensure_ascii=False))
        g = self.groups()
        self.assertIn("教务处签字", g["you"]); self.assertNotIn("教务处签字", g["stale"])

    def test_act_done_skip_tomorrow_on_bundle_and_single(self):
        os.environ["XLYS_NOW"] = "2026-11-09T08:00:00+08:00"
        self.notes(advance={"B-shetuan": {"did": "社长要名单", "you": "在群里接龙"}})   # 没有 settle：留在“需要你动手”
        self.assertIn("社团活动报名 + 交钱", self.groups()["you"])
        n = len(app.load_undo())
        b = brief.act("B-shetuan", "tomorrow")
        e = next(x for x in b["groups"][0]["items"] if x["id"] == "B-shetuan")
        self.assertEqual(e["when"], "明天")
        self.assertEqual(self.state()["dues"][self.ids["社团活动交钱"]], "2026-11-10")
        self.assertEqual(len(app.load_undo()), n + 1)
        b = brief.act("B-shetuan", "done")
        self.assertNotIn("社团活动报名 + 交钱", json.dumps(b["groups"], ensure_ascii=False))
        st = self.state()
        self.assertIn(self.ids["社团活动报名"], st["done"]); self.assertIn(self.ids["社团活动交钱"], st["done"])
        app.undo()
        self.assertIn("社团活动报名 + 交钱", self.groups()["you"])
        b = brief.act(self.ids["教务处签字"], "skip")
        self.assertNotIn("教务处签字", json.dumps(b["groups"], ensure_ascii=False))
        with self.assertRaises(app.ActionError):
            brief.act("不存在", "done")
        with self.assertRaises(app.ActionError):
            brief.act(self.ids["写课程论文"], "explode")

    def test_stale_scan_when_notes_are_not_today(self):
        cfg = json.loads((self.data / "config.json").read_text())
        cfg["automation_id"] = "launchd"
        (self.data / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        self.notes(generated="2026-11-08T07:30:00+08:00")
        b = brief.build(write_latest=False)
        self.assertTrue(b["stale_scan"])
        self.assertEqual(b["stale_note"], "简报上次生成于昨天 07:30。今天的简报还没更新。"
                                          "点菜单栏心里有数里的 ↻（重扫一次）补跑，大约 15 到 30 分钟。")
        self.assertIn(b["stale_note"], duty.render_text())
        import push
        self.assertIn(b["stale_note"], push.render(b))

    def test_stale_note_says_how_long_why_and_what_to_do(self):
        cfg = json.loads((self.data / "config.json").read_text())
        cfg["automation_id"] = "92e01fbd"
        (self.data / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        self.notes(generated="2026-11-07T07:31:00+08:00")
        note = brief.build(write_latest=False)["stale_note"]
        self.assertTrue(note.startswith("简报上次生成于11/7 07:31。今天的简报还没更新。"), note)
        self.assertNotIn("之后的微信还没读过", note)
        # 今天到点检查时没网：说出原因，叫他等网好了再补跑
        (self.data / "scan-precheck.json").write_text(json.dumps({"at": "2026-11-09T07:30:05+08:00", "code": 2, "msg": "连不上模型服务"}))
        note = brief.build(write_latest=False)["stale_note"]
        self.assertIn("今天 07:30 到点检查时连不上模型服务，没有启动。等网络好了，点菜单栏", note)
        # 昨天的没网记录不算今天的原因
        (self.data / "scan-precheck.json").write_text(json.dumps({"at": "2026-11-08T07:30:05+08:00", "code": 2, "msg": "连不上模型服务"}))
        self.assertNotIn("连不上", brief.build(write_latest=False)["stale_note"])
        # 上一轮开了头没收尾（标记留了一小时以上）：说可能卡住了
        mark = self.data / "scan-running"; mark.touch()
        old = brief.xlys.now().timestamp() - 7200
        os.utime(mark, (old, old))
        self.assertIn("上一轮扫描开始后没跑完，可能卡住了。点菜单栏", brief.build(write_latest=False)["stale_note"])
        # 正在跑的（标记很新）不算卡住
        fresh = brief.xlys.now().timestamp() - 600
        os.utime(mark, (fresh, fresh))
        self.assertNotIn("卡住", brief.build(write_latest=False)["stale_note"])

    def test_no_stale_note_when_scanned_today(self):
        cfg = json.loads((self.data / "config.json").read_text())
        cfg["automation_id"] = "launchd"
        (self.data / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        b = brief.build(write_latest=False)
        self.assertFalse(b["stale_scan"]); self.assertIsNone(b["stale_note"])

    def test_no_stale_warning_without_ai_scan(self):
        self.write_config(sources={"chaoxi": True, "wechat": False})
        self.notes(generated="2026-11-08T07:30:00+08:00")
        self.assertFalse(brief.build(write_latest=False)["stale_scan"])

    def test_brief_latest_can_be_turned_off(self):
        os.environ["XLYS_BRIEF_NO_WRITE"] = "1"
        brief.build()
        self.assertFalse((self.data / "brief-latest.json").exists())

    def test_text_brief_is_grouped_and_honest(self):
        settle.apply()
        t = duty.render_text()
        self.assertTrue(t.startswith("到明天 07:30 前，1 件要你动手，1 件等你一句话。"))
        self.assertIn("需要你动手（1）：", t); self.assertIn("   你只需：带学生证去教务处 302 签字", t)
        self.assertIn("AI 可以接着做（1）：", t)
        self.assertIn("在等别人（1）：", t); self.assertIn("· 今天 · 等助教回复实验分组", t)
        self.assertNotIn("你 11/8 问过助教", t, "在等别人的不展开 did")
        self.assertIn("已替你结掉（2）：", t); self.assertNotIn("老师回“收到”", t)
        self.assertIn("前提：", t)


class DispatchTests(BriefEnv):
    def setUp(self):
        super().setUp()
        self.log = self.tmp / "agent.jsonl"
        os.environ["FAKE_AGENT_LOG"] = str(self.log)
        self.eid = self.ids["写课程论文"]
        cfg = json.loads((self.data / "config.json").read_text())
        cfg["dispatch"] = {"runner": "orca"}
        (self.data / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))

    def fake(self):
        os.environ["XLYS_DISPATCH_FAKE"] = str(FAKES / "fake_agent.py")

    def item(self, b, iid):
        return next(x for g in b["groups"] for x in g["items"] if x["id"] == iid)

    def test_default_runner_is_claude(self):
        cfg = json.loads((self.data / "config.json").read_text())
        cfg.pop("dispatch")
        (self.data / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        self.assertEqual(dispatch._cfg()["runner"], "claude")

    def test_own_prompt_overrides_generic(self):
        own = self.data / "prompts" / "dispatch.md"
        own.parent.mkdir(exist_ok=True)
        own.write_text("我自己的版本 {{id}}", encoding="utf-8")
        self.fake()
        dispatch.start(self.eid)
        call = json.loads(self.log.read_text().splitlines()[0])
        prompt = call["argv"][call["argv"].index("--prompt") + 1]
        self.assertEqual(prompt, f"我自己的版本 {self.eid}")

    def test_fail_closed_without_fake(self):
        with self.assertRaises(dispatch.DispatchError):
            dispatch.start(self.eid)
        self.assertFalse(self.log.exists())
        self.assertEqual(dispatch.load(), {})
        for runner in ("orca", "claude"):
            with self.assertRaises(dispatch.DispatchError):
                dispatch.command({"runner": runner}, "x")

    def test_idle_running_done(self):
        self.fake()
        self.assertEqual(self.item(brief.build(write_latest=False), self.eid)["dispatch"]["status"], "idle")
        b = dispatch.start(self.eid, "论文 3000 字")
        it = self.item(b, self.eid)
        self.assertEqual(it["dispatch"]["status"], "running"); self.assertEqual(it["dispatch"]["session"], "fake-term-1")
        self.assertNotIn("dispatch", it["actions"])
        call = json.loads(self.log.read_text().splitlines()[0])
        self.assertEqual(call["runner"], "orca")
        argv = call["argv"]
        self.assertEqual(argv[1:5], ["agent", "launch", "--agent", "claude"])
        self.assertEqual(argv[argv.index("--worktree") + 1], f"path:{ROOT}"); self.assertEqual(argv[-1], "--json")
        prompt = argv[argv.index("--prompt") + 1]
        for must in ("不发送任何消息或邮件", "不提交作业", "不改他的原文件", "不花钱", "写课程论文", "论文 3000 字",
                     "题目和格式要求在课程群", f"finish --id {self.eid}", str(self.data / "advance")):
            self.assertIn(must, prompt)
        self.assertNotIn("{{", prompt)
        # Agent 做完，用命令行回执
        res = self.data / "advance" / f"{self.eid}-论文初稿.md"; res.parent.mkdir(exist_ok=True); res.write_text("初稿", encoding="utf-8")
        p = subprocess.run([sys.executable, str(ROOT / "scripts" / "dispatch.py"), "finish", "--id", self.eid, "--result", str(res),
                            "--note", "确认后在学习通提交"], capture_output=True, text=True, env=dict(os.environ))
        self.assertEqual(p.returncode, 0, p.stderr)
        b = brief.build(write_latest=False)
        it = self.item(b, self.eid)
        self.assertEqual(it["dispatch"]["status"], "done"); self.assertEqual(it["dispatch"]["result_path"], str(res.resolve()))
        self.assertEqual(it["artifact"]["name"], res.name); self.assertIn("open_artifact", it["actions"])
        self.assertIn("看一眼", it["you"]); self.assertIn("确认后在学习通提交", it["you"]); self.assertIn("交给 AI 起草好了", it["did"])
        self.assertIn(self.eid, [x["id"] for x in b["groups"][2]["items"]])
        events = [json.loads(l)["event"] for l in (self.data / "dispatch-log.jsonl").read_text().splitlines()]
        self.assertEqual(events, ["start", "finish"])
        # 同一个回执重复登记：不会把 did 再追加一遍
        dispatch.finish(self.eid, str(res), "确认后在学习通提交")
        self.assertEqual(self.item(brief.build(write_latest=False), self.eid)["did"].count("交给 AI 起草好了"), 1)

    def test_launch_failure_and_fail_receipt(self):
        self.fake()
        os.environ["FAKE_AGENT_FAIL"] = "1"
        it = self.item(dispatch.start(self.eid), self.eid)
        self.assertEqual(it["dispatch"]["status"], "failed"); self.assertIn("launch refused", it["dispatch"]["error"])
        self.assertIn("dispatch", it["actions"], "失败了可以再派")
        os.environ.pop("FAKE_AGENT_FAIL")
        dispatch.start(self.eid)
        dispatch.fail(self.eid, "照片读不到")
        it = self.item(brief.build(write_latest=False), self.eid)
        self.assertEqual((it["dispatch"]["status"], it["dispatch"]["error"]), ("failed", "照片读不到"))

    def test_timeout_shows_failed_and_can_redispatch(self):
        self.fake()
        dispatch.start(self.eid)
        with self.assertRaises(dispatch.Busy):
            dispatch.start(self.eid)
        os.environ["XLYS_NOW"] = "2026-11-09T10:01:00+08:00"
        it = self.item(brief.build(write_latest=False), self.eid)
        self.assertEqual(it["dispatch"]["status"], "failed"); self.assertIn("超时", it["dispatch"]["error"])
        self.assertEqual(self.item(dispatch.start(self.eid), self.eid)["dispatch"]["status"], "running")

    def test_finish_only_accepts_files_in_advance(self):
        self.fake()
        dispatch.start(self.eid)
        outside = self.tmp / "x.md"; outside.write_text("x")
        with self.assertRaises(app.ActionError):
            dispatch.finish(self.eid, str(outside))
        with self.assertRaises(app.ActionError):
            dispatch.finish("没派过", str(outside))


class BriefHttpTests(BriefEnv):
    def setUp(self):
        super().setUp()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), serve.H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); super().tearDown()

    def req(self, path, body=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if body is None else json.dumps(body).encode(),
                                   headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r) as f: return f.status, json.loads(f.read())
        except urllib.error.HTTPError as e:
            with e: return e.code, json.loads(e.read())

    def test_menu_rejects_missing_bundle_member_and_reports_partial_failure(self):
        from unittest import mock
        a, b = self.ids["社团活动报名"], self.ids["社团活动交钱"]
        def menu(action):
            return self.req("/api/brief/act", {"id": "B-shetuan", "act": action})
        self.notes(bundles=[{"id": "B-shetuan", "ids": [a, "missing"], "due": "2026-11-09"}])
        for action in ("done", "skip"):
            code, result = menu(action)
            self.assertEqual(code, 400)
            self.assertIn("缺失", result["error"])
            self.assertFalse(app.load_state()["done"] or app.load_state()["skip"])
        self.notes()
        led = app.load_ledger()
        led["items"][b]["chaoxi"] = {"item_id": "fake", "kind": "checklist"}
        app.xlys.write_json(self.data / "ledger.json", led)
        self.chaoxi([{"id": "fake", "title": "社团活动交钱", "date": None}])
        with mock.patch.dict(os.environ, {"FAKE_CHAOXI_FAIL": "1"}):
            code, result = menu("done")
            self.assertEqual(code, 409)
            self.assertIn("已撤回前 1 条", result["error"])
            self.assertFalse(app.load_state()["done"])
        self.assertEqual(menu("done")[0], 200)
        self.assertEqual(set(app.load_state()["done"]), {a, b})
        self.assertTrue(self.cx()["items"][0]["completed"])

    def test_brief_act_undo_and_dispatch_409(self):
        settle.apply()
        code, b = self.req("/api/brief")
        self.assertEqual(code, 200); self.assertEqual(set(b), CONTRACT_TOP)
        code, b = self.req("/api/brief/act", {"id": "B-shetuan", "act": "reopen"})
        self.assertEqual(code, 200); self.assertIn("社团活动报名 + 交钱", self.groups(b)["you"])
        self.req("/api/undo", {})
        self.assertIn("社团活动报名 + 交钱", self.groups(self.req("/api/brief")[1])["settled"])
        self.assertEqual(self.req("/api/brief/act", {"id": "x", "act": "nope"})[0], 400)
        eid = self.ids["写课程论文"]
        code, j = self.req("/api/dispatch", {"id": eid})
        self.assertEqual(code, 503, "测试里没有 fake：拒绝启动真实 Agent")
        os.environ["XLYS_DISPATCH_FAKE"] = str(FAKES / "fake_agent.py")
        code, b = self.req("/api/dispatch", {"id": eid, "note": "先列提纲"})
        self.assertEqual(code, 200)
        self.assertEqual(next(x for x in b["groups"][2]["items"] if x["id"] == eid)["dispatch"]["status"], "running")
        self.assertEqual(self.req("/api/dispatch", {"id": eid})[0], 409)


if __name__ == "__main__":
    import unittest; unittest.main()
