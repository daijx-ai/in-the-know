import json, os, threading, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from helpers import Env
import serve, app, collect, merge

class ServeTests(Env):
    def setUp(self):
        super().setUp()
        self.chaoxi([
            {"id": "R1", "title": "上班打卡", "date": "2026-11-02", "time": "09:00", "repeat_rule": "weekly"},
            {"id": "C1", "title": "报名校园创新赛", "date": None},
        ])
        collect.main(["--only", "chaoxi"])
        self.cand_file("20261109-090000.json", [
            {"source": "wechat", "source_ref": "班级群·1", "quote": "11月11日12:00前填共享文档", "title": "要不要申请三好学生",
             "type": "decide", "dom": "学校", "due": "2026-11-11", "whose": "mine", "confidence": 0.9, "reason": "@所有人"},
            {"source": "minutes", "source_ref": "tok·会·0", "quote": "向王同学咨询开放日", "title": "向王同学问开放日", "type": "do",
             "dom": "个人", "whose": "unsure", "confidence": 0.5, "reason": "拿不准"},
            {"source": "minutes", "source_ref": "tok·会·1", "quote": "写周报", "title": "写周报", "type": "do",
             "dom": "实习", "whose": "mine", "confidence": 0.5, "reason": "说话人1"},
        ], scans=[{"source": "wechat", "state": "ok", "range": "合成", "read": "3 条", "found": 1, "note": "合成"}])
        merge.main([])
        self.start()

    def start(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), serve.H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        self.srv.shutdown(); self.srv.server_close()

    def tearDown(self):
        self.stop(); super().tearDown()

    def req(self, path, body=None, origin=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if body is None else json.dumps(body).encode(),
                                   headers={"Content-Type": "application/json", **({"Origin": origin} if origin else {})})
        try:
            with urllib.request.urlopen(r) as f: return f.status, json.loads(f.read())
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read())

    def item(self, D, t):
        return next(i for i in D["items"] if i["t"] == t)

    def test_page_and_data(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/") as f:
            html = f.read().decode(); self.assertIn("心里有数", html); self.assertNotIn("data.js", html)
        code, j = self.req("/api/data")
        D = j["D"]
        self.assertEqual(D["today"], "2026-11-09")
        self.assertEqual({i["t"] for i in D["items"]}, {"报名校园创新赛", "要不要申请三好学生"})
        self.assertEqual([t["title"] for t in D["tray"]], ["写周报"])
        self.assertEqual([r["text"] for r in D["folded"]["unsure"]], ["向王同学问开放日"])
        self.assertTrue(any(m["kind"] == "routine" for m in D["mismatches"]))
        self.assertTrue(any(s["stale"] for s in D["today_chaoxi"]))
        st = {s["id"]: s["state"] for s in D["sources"]}
        self.assertEqual(st["chaoxi"], "ok"); self.assertEqual(st["wechat"], "warn"); self.assertEqual(st["minutes"], "fail")

        wx = next(s for s in D["sources"] if s["id"] == "wechat")
        self.assertIsNone(wx["coverage_at"])
        self.assertIn("应读范围未配置", wx["note"])
        duty = self.req("/api/duty")[1]
        self.assertEqual(duty["stale_note"], self.req("/api/brief")[1]["stale_note"])
        self.assertIn("应读范围未配置", duty["stale_note"])

    def test_actions_persist_and_undo(self):
        D = self.req("/api/data")[1]["D"]
        sid = self.item(D, "要不要申请三好学生")["id"]
        tray = D["tray"][0]["id"]; fold = D["folded"]["unsure"][0]["id"]
        self.assertTrue(self.req("/api/action", {"id": sid, "action": "drop", "payload": {"cond": "周日回看"}})[1]["ok"])
        self.req("/api/action", {"id": sid, "action": "undrop"})
        self.req("/api/action", {"id": sid, "action": "setdue", "payload": {"date": "2026-11-10"}})
        self.req("/api/action", {"id": tray, "action": "accept"})
        self.req("/api/action", {"id": fold, "action": "rescue"})
        self.req("/api/action", {"id": sid, "action": "skip", "payload": {"why": "别人做了"}})
        code, j = self.req("/api/action", {"id": None, "action": "add", "payload": {"title": "周三前问助教实验 2", "type": "due", "dom": "学校", "miss": "none"}})
        self.assertEqual(code, 200)
        S = j["S"]; self.assertEqual(S["skip"][sid], "别人做了"); self.assertEqual(S["dues"][sid], "2026-11-10")
        self.assertEqual(S["misses"], {"source": 1, "none": 1})
        titles = {i["t"] for i in j["D"]["items"]}
        self.assertTrue({"写周报", "向王同学问开放日", "周三前问助教实验 2"} <= titles)
        # 重启服务：状态还在
        self.stop(); self.start()
        S2 = self.req("/api/data")[1]["S"]
        self.assertEqual(S2["skip"][sid], "别人做了"); self.assertEqual(S2["undo"], 7)
        j = self.req("/api/undo", {})[1]
        self.assertNotIn("周三前问助教实验 2", {i["t"] for i in j["D"]["items"]})
        j = self.req("/api/undo", {})[1]
        self.assertNotIn(sid, j["S"]["skip"])
        self.assertEqual(self.req("/api/action", {"id": sid, "action": "skip", "payload": {"why": "随便"}})[0], 400)

    def test_origin_guard(self):
        code, j = self.req("/api/action", {"id": "x", "action": "done"}, origin="http://evil.example")
        self.assertEqual(code, 403)
        # 本机别的端口上的页面也不行
        self.assertEqual(self.req("/api/action", {"id": "x", "action": "done"}, origin="http://127.0.0.1:1")[0], 403)

    def test_host_guard_blocks_dns_rebinding(self):
        """别的网站把自己的域名指到 127.0.0.1 时，Host 是它的域名：读和写都要挡住（旧代码只比前缀、GET 不查）。"""
        import http.client
        def raw(method, host, body=None):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.putrequest(method, "/api/data", skip_host=True)
            c.putheader("Host", host)
            data = json.dumps(body).encode() if body is not None else b""
            c.putheader("Content-Length", str(len(data)))
            c.endheaders(data)
            r = c.getresponse(); r.read(); c.close()
            return r.status
        for host in (f"evil.example:{self.port}", f"localhost.evil.example:{self.port}", f"127.0.0.1.evil.example:{self.port}", "127.0.0.1:1"):
            self.assertEqual(raw("GET", host), 403, host)
            self.assertEqual(raw("POST", host, {"q": "x"}), 403, host)
        self.assertEqual(raw("GET", f"127.0.0.1:{self.port}"), 200)
        self.assertEqual(raw("GET", f"localhost:{self.port}"), 200)

    def test_chaoxi_complete_reopen_and_failure_keeps_state(self):
        D = self.req("/api/data")[1]["D"]
        cid = self.item(D, "报名校园创新赛")["id"]
        self.assertTrue(self.item(D, "报名校园创新赛")["chaoxi"])
        j = self.req("/api/action", {"id": cid, "action": "done"})[1]
        self.assertIn("朝夕里也勾了", j["label"])
        it = next(x for x in self.cx()["items"] if x["id"] == "C1"); self.assertTrue(it["completed"])
        ch = [c for c in self.cx()["calls"] if c["mode"] == "--change"][-1]
        self.assertEqual(ch["req"]["op"], "complete"); self.assertTrue(ch["req"]["if_match"].startswith("r"))
        j = self.req("/api/undo", {})[1]
        self.assertFalse(next(x for x in self.cx()["items"] if x["id"] == "C1")["completed"], "撤销时朝夕里也取消勾")
        self.assertNotIn(cid, j["S"]["done"])
        os.environ["FAKE_CHAOXI_FAIL"] = "1"
        code, j = self.req("/api/action", {"id": cid, "action": "done"})
        self.assertEqual(code, 409)
        os.environ.pop("FAKE_CHAOXI_FAIL")
        self.assertNotIn(cid, self.req("/api/data")[1]["S"]["done"], "写朝夕失败不改本地")

    def test_schedule_capture_reschedule_conflict(self):
        D = self.req("/api/data")[1]["D"]
        sid = self.item(D, "要不要申请三好学生")["id"]
        rid = f"xlys-{sid}-20261109-090000"
        j = self.req("/api/action", {"id": sid, "action": "schedule", "payload": {"date": "2026-11-09", "time": "18:00", "duration": 60, "request_id": rid}})[1]
        self.assertIn("created", j["label"])
        cap = [c for c in self.cx()["calls"] if c["mode"] == "--capture"][0]["req"]
        self.assertEqual(cap["request_id"], rid); self.assertEqual(cap["time"], "18:00")
        self.assertEqual(j["S"]["sched"][sid]["label"], "今天 18:00")
        j = self.req("/api/action", {"id": sid, "action": "schedule", "payload": {"date": "2026-11-10", "time": "20:00", "duration": 30}})[1]
        it = next(x for x in self.cx()["items"] if x.get("capture_request_id") == rid)
        self.assertEqual((it["date"], it["time"]), ("2026-11-10", "20:00"))
        # 完成：排进过朝夕的也同步勾掉
        self.req("/api/action", {"id": sid, "action": "done"})
        self.assertTrue(next(x for x in self.cx()["items"] if x.get("capture_request_id") == rid)["completed"])
        # 冲突：朝夕返回 conflict 时不改本地
        real = app.chaoxi_run
        app.chaoxi_run = lambda mode, p, cfg=None, dry=False: ({"ok": False, "status": "conflict", "saved": False}
                                                                 if mode == "--change" and not dry else real(mode, p, cfg, dry))
        try:
            code, j = self.req("/api/action", {"id": sid, "action": "reopen"})
        finally:
            app.chaoxi_run = real
        self.assertEqual(code, 409); self.assertIn("去朝夕看", j["error"])
        self.assertIn(sid, self.req("/api/data")[1]["S"]["done"])

    def test_pause_requires_confirm(self):
        D = self.req("/api/data")[1]["D"]
        mm = next(m for m in D["mismatches"] if m["kind"] == "routine")
        self.assertEqual(self.req("/api/action", {"action": "pause", "payload": {"id": mm["id"]}})[0], 400)
        self.assertEqual(not any(c["mode"] == "--change" for c in self.cx()["calls"]), True)
        j = self.req("/api/action", {"action": "pause", "payload": {"id": mm["id"], "confirmed": True}})[1]
        self.assertIn("暂停", j["label"])
        self.assertTrue(next(x for x in self.cx()["items"] if x["id"] == "R1")["paused"])
        self.req("/api/undo", {})
        self.assertFalse(next(x for x in self.cx()["items"] if x["id"] == "R1")["paused"])

    def test_assistant_question_can_leave_no_log(self):
        before = app.load_state()
        title = "要不要申请三好学生"
        code, result = self.req("/api/ask", {"q": title, "record": False})
        self.assertEqual(code, 200)
        self.assertEqual(app.load_state(), before, "只读验收不能产生漏网记录")
        self.assertEqual(result, self.req("/api/ask", {"q": title})[1])
        self.assertEqual(len(app.load_state()["misses"]), len(before["misses"]) + 1)

    def test_ask_contract_and_closed_actions(self):
        title = "要不要申请三好学生"
        self.assertEqual(self.req("/api/ask", {"q": "  "})[0], 400)
        code, reply = self.req("/api/ask", {"q": title})
        self.assertEqual(code, 200)
        self.assertEqual(set(reply), {"q", "state", "say", "entry", "hit", "sure"})
        iid = reply["entry"]["id"]
        self.req("/api/action", {"id": iid, "action": "done"})
        closed = self.req("/api/ask", {"q": title})[1]
        self.assertEqual(closed["state"], "held")
        self.assertIn("已完成", closed["say"])
        self.assertIsNone(closed["entry"])
        self.req("/api/undo", {})
        self.assertEqual(self.req("/api/ask", {"q": title})[1]["entry"]["id"], iid)
        self.assertEqual(self.req("/api/ask", {"q": "向王同学问开放日"})[1]["state"], "missed")
        self.assertEqual(self.req("/api/ask", {"q": "火星旅行"})[1]["state"], "none")

    def test_forgot(self):
        j = self.req("/api/forgot", {"q": "报名校园创新赛"})[1]
        self.assertEqual(j["result"], "ledger")
        j = self.req("/api/forgot", {"q": "问王同学开放日"})[1]
        self.assertEqual(j["result"], "source"); self.assertEqual(j["hit"]["where"], "fold")
        j = self.req("/api/forgot", {"q": "买猫粮和洗衣液"})[1]
        self.assertEqual(j["result"], "none"); self.assertIn("录音（飞书妙记）", j["unchecked"])
        st = json.loads((self.data / "state.json").read_text())
        self.assertEqual(len(st["misses"]), 3, "核查结果写进漏网记录")

if __name__ == "__main__":
    import unittest; unittest.main()
