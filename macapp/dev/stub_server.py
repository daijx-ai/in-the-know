#!/usr/bin/env python3
"""心里有数菜单栏应用的桩服务：纯标准库，按 HTTP 合同提供全部接口，数据在内存里真的会变。

用法：python3 dev/stub_server.py [--port 47827] [--scenario normal|empty|sparse|stale|error500]
                                  [--due-in 分钟] [--dispatch-secs 5] [--log 访问日志路径]
数据来自同目录 fixture-brief.json（全部编造），日期会换成今天。访问日志打到 stdout（和 --log 文件）。
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
TZ = dt.timezone(dt.timedelta(hours=8))
ORDER = [("you", "需要你动手"), ("say", "等你一句话"), ("ai", "AI 可以接着做"),
         ("wait", "在等别人"), ("stale", "过点了，我核不到"), ("settled", "已替你结掉")]
LOCK = threading.Lock()


def now() -> dt.datetime:
    return dt.datetime.now(TZ).replace(microsecond=0)


def iso(t: dt.datetime | None = None) -> str:
    return (t or now()).isoformat()


class State:
    def __init__(self, args):
        self.args = args
        raw = (HERE / "fixture-brief.json").read_text(encoding="utf-8")
        raw = raw.replace("2026-11-23", now().date().isoformat())
        raw = raw.replace("__DEV__/", str(HERE) + "/")
        b = json.loads(raw)
        self.meta = {k: b.get(k) for k in ("generated", "scan_at", "stale_scan", "handover")}
        self.groups = {g["key"]: g["items"] for g in b["groups"]}
        self.origin: dict[str, tuple[str, dict]] = {}   # 被结掉 / 挪走的条目从哪来
        self.undo: list[tuple] = []
        self.refresh = {"running": False, "started": None, "finished": None, "ok": None, "out": "", "only": None, "wechat": None}
        sc = args.scenario
        if sc == "empty":
            self.groups = {k: [] for k, _ in ORDER}
        elif sc == "sparse":
            # 合同里所有可空字段都给 null 或干脆不给
            for items in self.groups.values():
                for n, it in enumerate(items):
                    for j, k in enumerate(("due", "blocked", "artifact", "evidence", "dispatch", "did", "you", "when", "dom")):
                        if (n + j) % 2:
                            it.pop(k, None)
                        else:
                            it[k] = None
            for k in ("generated", "scan_at", "handover"):
                self.meta[k] = None
        elif sc == "stale":
            self.meta["stale_scan"] = True
            self.meta["scan_at"] = iso(now() - dt.timedelta(days=1, hours=2))
        if args.due_in is not None:
            for it in self.groups["you"]:
                if not it.get("overdue"):
                    t = now() + dt.timedelta(minutes=args.due_in)
                    it["due"], it["when"] = iso(t), "今天 " + t.strftime("%H:%M")
                    break

    def snapshot(self):
        return copy.deepcopy((self.groups, self.origin, self.meta))

    def push(self):
        self.undo.append(self.snapshot())
        del self.undo[:-50]

    def tick(self):
        """派出去的事过几秒就做完（运筹学那条和带“失败”的补充会失败，用来演示 failed）。"""
        for items in self.groups.values():
            for it in items:
                d = it.get("dispatch") or {}
                if d.get("status") == "running" and d.get("_due") and time.time() >= d["_due"]:
                    if "fuxi" in it["id"] or "失败" in (d.get("_note") or ""):
                        d.update(status="failed", finished=iso(), error="桩服务：故意失败，演示用")
                    else:
                        d.update(status="done", finished=iso(), error=None,
                                 result_path=str(HERE / "samples" / "选题邮件-草稿.md"))
                    d.pop("_due", None)

    def brief(self):
        self.tick()
        groups = [{"key": k, "title": t, "items": [self.public(i) for i in self.groups.get(k, [])]} for k, t in ORDER]
        counts = {g["key"]: len(g["items"]) for g in groups}
        nxt = (groups[0]["items"] or groups[1]["items"] or [None])[0]
        hand = self.meta.get("handover")
        if counts["you"] + counts["say"]:
            head = f"到{hand or '明早'}前，{counts['you']} 件要你动手，{counts['say']} 件等你一句话。"
        else:
            head = f"到{hand or '明早'}前，没有要你动手的事。"
        return {"ok": True, **self.meta, "generated": iso(), "headline": head, "counts": counts, "next": nxt, "groups": groups}

    @staticmethod
    def public(it):
        o = copy.deepcopy(it)
        if isinstance(o.get("dispatch"), dict):
            o["dispatch"] = {k: v for k, v in o["dispatch"].items() if not k.startswith("_")}
        return o

    def find(self, id_):
        for k, items in self.groups.items():
            for i, it in enumerate(items):
                if it["id"] == id_:
                    return k, i, it
        raise KeyError("没有这一条：" + str(id_))

    @staticmethod
    def when_of(b):
        """和 scripts/brief.py resolve_when 同一套：今晚 20:00 / 明天 / 本周六 / 下周一 / 指定日期（可带时刻）。"""
        t = now(); today, wd = t.date(), t.weekday()
        w = b.get("when")
        if w == "tonight":
            if t.strftime("%H:%M") >= "20:00":
                raise ValueError("已经过了今晚 20:00，换明天或选个日期")
            return today, "20:00"
        if w == "tomorrow":
            return today + dt.timedelta(days=1), None
        if w == "weekend":
            return today + dt.timedelta(days=5 - wd if wd < 5 else 12 - wd), None
        if w == "nextmon":
            return today + dt.timedelta(days=7 - wd), None
        if w == "date":
            d = dt.date.fromisoformat(str(b.get("date") or ""))
            if d < today:
                raise ValueError("不能排到已经过去的时间")
            return d, (b.get("time") or None)
        raise ValueError("改期要选：今晚 / 明天 / 本周末 / 下周一 / 选日期")

    @staticmethod
    def day_label(d, clock):
        n = (d - now().date()).days
        day = {0: "今天", 1: "明天", 2: "后天"}.get(n) or (f"周{'一二三四五六日'[d.weekday()]}" if 0 < n < 7 else f"{d.month}/{d.day}")
        return f"{day} {clock}" if clock else day

    def act(self, id_, act, body=None):
        if act == "settle_stale_all":
            self.push()
            for it in self.groups["stale"]:
                self.origin[it["id"]] = ("stale", copy.deepcopy(it))
                self.groups["settled"].insert(0, self.settle(it, "你一键划掉了"))
            self.groups["stale"] = []
            return
        k, i, it = self.find(id_)
        if act not in it.get("actions", []) and act != "reopen":
            raise ValueError(f"这一条不能“{act}”")
        self.push()
        if act in ("done", "skip"):
            self.groups[k].pop(i)
            self.origin[it["id"]] = (k, copy.deepcopy(it))
            word = "完成" if act == "done" else "不用做"
            self.groups["settled"].insert(0, self.settle(it, f"你在菜单栏点了“{word}”（{now():%H:%M}）"))
        elif act == "tomorrow":
            self.groups[k].pop(i)
            self.origin[it["id"]] = (k, copy.deepcopy(it))
        elif act == "reschedule":
            d, clock = self.when_of(body or {})
            label = self.day_label(d, clock)
            due = dt.datetime.combine(d, dt.time(*map(int, clock.split(":"))) if clock else dt.time(23, 59), TZ)
            it.update(scheduled={"date": d.isoformat(), "time": clock, "label": label}, when="已排 " + label,
                      due=iso(due), overdue=False)
            if d > now().date() + dt.timedelta(days=1):   # 排到交接之后：和真实服务一样，不在今天的简报里
                self.groups[k].pop(i)
                self.origin[it["id"]] = (k, copy.deepcopy(it))
            return f"已排进朝夕：{label}"
        elif act == "reopen":
            if k != "settled":
                raise ValueError("这一条没有结掉")
            self.groups[k].pop(i)
            src, orig = self.origin.pop(it["id"], ("you", {**it, "evidence": None, "actions": ["done", "skip", "reschedule"]}))
            self.groups[src].insert(0, orig)
        else:
            raise ValueError("不认识的动作：" + str(act))

    @staticmethod
    def settle(it, evidence):
        return {"id": it["id"], "title": it["title"], "dom": it.get("dom"), "when": None, "evidence": evidence,
                "actions": ["reopen"], "dispatch": None, "scheduled": None}

    def dispatch(self, id_, note):
        _, _, it = self.find(id_)
        d = it.get("dispatch") or {}
        if d.get("status") == "running":
            return False
        if "dispatch" not in it.get("actions", []):
            raise ValueError("这一条不能交给 AI")
        self.push()
        it["dispatch"] = {"status": "running", "started": iso(), "finished": None, "result_path": None,
                          "session": "stub-" + id_, "error": None, "_due": time.time() + self.args.dispatch_secs, "_note": note}
        return True

    def ask(self, q):
        for items in self.groups.values():
            for it in items:
                if q in it["title"] or any(ch in it["title"] for ch in q if len(q) <= 4 and ch.strip()):
                    return {"q": q, "state": "held", "say": f"在。{it['title']}，{it.get('when') or '没定日期'}。",
                            "entry": {"title": it["title"], "when": it.get("when")}, "hit": {"id": it["id"], "sure": True}, "sure": True}
        return {"q": q, "state": "none", "say": "我查过的地方都没有这件事。要我现在记下来吗？", "entry": None, "hit": None, "sure": False}


class H(BaseHTTPRequestHandler):
    server_version = "xlys-stub/1"
    st: State = None  # type: ignore
    logf = None

    def log_message(self, fmt, *a):
        line = f"{dt.datetime.now():%H:%M:%S} {self.command} {self.path} {a[1] if len(a) > 1 else ''} " \
               f"origin={self.headers.get('Origin')} host={self.headers.get('Host')}"
        print(line, flush=True)
        if H.logf:
            with open(H.logf, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        p = self.path.split("?")[0]
        with LOCK:
            if p == "/api/health":
                return self._json({"ok": True, "now": iso()})
            if p == "/api/brief":
                if self.st.args.scenario == "error500":
                    return self._json({"ok": False, "error": "服务出错：桩服务故意返回 500"}, 500)
                return self._json(self.st.brief())
            if p == "/api/refresh":
                r = self.st.refresh
                if r["running"] and time.time() - r["_t"] > 3:
                    r.update(running=False, finished=iso(), ok=True)
                return self._json({k: v for k, v in r.items() if not k.startswith("_")})
            if p == "/":
                body = "<!doctype html><meta charset=utf-8><title>心里有数（桩）</title>" \
                       "<body style='font:15px -apple-system;padding:40px'><h2>心里有数 · 完整视图（桩服务）</h2>" \
                       "<p>真实服务这里是现有网页。</p>".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
        return self._json({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        p = self.path.split("?")[0]
        o, host = self.headers.get("Origin"), self.headers.get("Host", "")
        if not host.startswith(("127.0.0.1", "localhost")) or (o and not o.startswith(("http://127.0.0.1", "http://localhost"))):
            return self._json({"ok": False, "error": "只接受本机页面的请求"}, 403)
        try:
            b = self._body()
            with LOCK:
                st = self.st
                if p == "/api/brief/act":
                    label = st.act(b.get("id"), b.get("act"), b)
                    return self._json({**st.brief(), **({"label": label} if label else {})})
                if p == "/api/dispatch":
                    if not st.dispatch(b.get("id"), b.get("note")):
                        return self._json({"ok": False, "error": "这件事 AI 已经在做了，等它做完"}, 409)
                    return self._json(st.brief())
                if p == "/api/undo":
                    if not st.undo:
                        return self._json({"ok": False, "error": "没有可以撤销的了"}, 400)
                    st.groups, st.origin, st.meta = st.undo.pop()
                    return self._json({"ok": True})
                if p == "/api/ask":
                    q = (b.get("q") or "").strip()
                    if not q:
                        return self._json({"ok": False, "error": "说一句再查"}, 400)
                    return self._json(st.ask(q))
                if p == "/api/refresh":
                    if not st.refresh["running"]:
                        st.refresh.update(running=True, started=iso(), finished=None, ok=None, _t=time.time())
                    return self._json({k: v for k, v in st.refresh.items() if not k.startswith("_")})
            return self._json({"ok": False, "error": "not found"}, 404)
        except (KeyError, ValueError) as e:
            return self._json({"ok": False, "error": str(e).strip("'\"")}, 400)
        except Exception as e:  # noqa: BLE001
            return self._json({"ok": False, "error": f"服务出错：{e}"}, 500)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=47827)
    ap.add_argument("--scenario", default="normal", choices=["normal", "empty", "sparse", "stale", "error500"])
    ap.add_argument("--due-in", type=int, default=None, help="把第一条没过点的 you 改成 N 分钟后到点")
    ap.add_argument("--dispatch-secs", type=float, default=5)
    ap.add_argument("--log", default=None)
    a = ap.parse_args()
    if a.port == 47817:
        print("47817 是真实服务的端口，桩服务不用它", file=sys.stderr)
        return 2
    H.st, H.logf = State(a), a.log
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    print(f"桩服务 http://127.0.0.1:{a.port} · 场景 {a.scenario}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
