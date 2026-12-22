#!/usr/bin/env python3
"""心里有数 · 本地服务。只监听 127.0.0.1，标准库实现。

GET  /                值班页（web/duty.html）：到什么时候之前不用想
GET  /list            全部清单（web/index.html）
GET  /api/route       今天的路线（下一步、这一天的固定点、每一站怎么做）
POST /api/route       {id, status, answer, expected?} 这一站走完了 / 不用走 / 重新打开
GET  /api/duty        值班简报数据
GET  /api/brief       精简简报：按“谁来动”分六组（scripts/brief.py；同时原子写 $DATA/brief-latest.json）
POST /api/brief/act   {id, act: done|skip|reschedule|reopen|settle_stale_all, when?, date?, time?} → 新的 brief（可 /api/undo）；tomorrow 仍认（旧客户端）
POST /api/dispatch    {id, note} 交给后台 Agent 起草（scripts/dispatch.py），立即返回新的 brief；同一条在跑时 409
GET  /api/artifact    ?id= 读 AI 备好的草稿（只限 $DATA/advance/ 里的文本）
POST /api/ask         {q, record?} 查询进度。只读核对传 record=false，不新增查询记录。
GET  /api/data        总账、状态、扫描记录、今天的朝夕时间轴、待读、对不上、候选和折叠项
POST /api/action      {id, action, payload} → 写 state.json（原子写），返回新数据
POST /api/undo        撤销最近一步（最多 50 步，服务端保存）
POST /api/refresh     {wechat: bool} 后台跑 collect.py && merge.py && 自动了结（settle.py）；wechat=true 时另外触发每天的 AI 扫描（本机定时任务或 Orca 自动化）
GET  /api/refresh     刷新进度
POST /api/forgot      {q} 我想起一件不在这里的：在总账、折叠项、14 天原始快照里检索
GET  /time            时间去哪了（web/time.html）
GET  /api/time        每天在这台电脑前的时间，按事情归类（scripts/timeuse.py；顺手把读到的存档）
GET  /phone           在手机上看：口令和扫码配对（web/phone-pair.html；手机页本身由 scripts/snapshot.py 生成上传）
GET  /api/phone       手机页的网址、口令和上次上传结果
GET  /api/health      存活检查

所有请求都只认地址栏里的 127.0.0.1 / localhost 本端口（Host 精确匹配），写请求另查 Origin。
"""
from __future__ import annotations

import json
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import brief  # noqa: E402
import dispatch  # noqa: E402
import duty  # noqa: E402
import route  # noqa: E402
import snapshot  # noqa: E402
import timeuse  # noqa: E402
import xlys  # noqa: E402

WEB = Path(__file__).resolve().parent.parent / "web" / "index.html"
DUTY = WEB.with_name("duty.html")
TIME = WEB.with_name("time.html")
PAIR = WEB.with_name("phone-pair.html")


class H(BaseHTTPRequestHandler):
    server_version = "xlys/1"

    def log_message(self, fmt, *args):  # 安静一点，只记错误
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            raise app.ActionError("请求太大")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def _local(self) -> bool:
        """Host 必须正好是 127.0.0.1 或 localhost 加本端口：挡住 DNS 重绑定（别的网站把自己的域名指到 127.0.0.1 来读本机数据）。"""
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _origin_ok(self) -> bool:
        # 只接受本页面发起的写请求，防止别的网页跨站 POST 到本机端口
        port = self.server.server_address[1]
        return self._local() and self.headers.get("Origin") in (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def do_GET(self):
        p, _, qs = self.path.partition("?")
        if not self._local():
            return self._json({"ok": False, "error": "只接受本机访问"}, 403)
        try:
            if p in ("/", "/duty"):
                self._send(200, DUTY.read_bytes(), "text/html; charset=utf-8")
            elif p in ("/list", "/index.html"):
                self._send(200, WEB.read_bytes(), "text/html; charset=utf-8")
            elif p == "/time":
                self._send(200, TIME.read_bytes(), "text/html; charset=utf-8")
            elif p == "/api/time":
                self._json(timeuse.view())
            elif p == "/api/duty":
                app.maybe_auto_refresh()
                self._json(duty.build_duty())
            elif p == "/api/brief":
                app.maybe_auto_refresh()
                self._json(brief.build())
            elif p == "/api/route":
                self._json(route.build())
            elif p == "/api/artifact":
                q = parse_qs(qs)
                if q.get("step"):
                    self._json(route.artifact(q["step"][0]))
                else:
                    self._json(duty.artifact((q.get("id") or [""])[0]))
            elif p == "/api/data":
                app.maybe_auto_refresh()
                self._json(app.build_view())
            elif p == "/api/refresh":
                self._json(app.refresh_status())
            elif p == "/phone":
                self._send(200, PAIR.read_bytes(), "text/html; charset=utf-8")
            elif p == "/api/phone":
                self._json(snapshot.pair_info())
            elif p == "/api/health":
                self._json({"ok": True, "now": xlys.iso()})
            else:
                self._json({"ok": False, "error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._json({"ok": False, "error": str(e)}, 500)

    def do_POST(self):
        p = self.path.split("?")[0]
        if not self._origin_ok():
            return self._json({"ok": False, "error": "只接受本机页面的请求"}, 403)
        try:
            b = self._body()
            if p == "/api/action":
                self._json(app.apply_action(b.get("id"), b.get("action"), b.get("payload")))
            elif p == "/api/undo":
                self._json(app.undo())
            elif p == "/api/refresh":
                self._json(app.start_refresh(only=b.get("only"), wechat=bool(b.get("wechat")), settle_after=True))
            elif p == "/api/brief/act":
                self._json(brief.act(b.get("id"), str(b.get("act") or ""), b))
            elif p == "/api/dispatch":
                iid = str(b.get("id") or "")
                if not iid:
                    raise app.ActionError("缺 id")
                self._json(dispatch.start(iid, b.get("note")))
            elif p == "/api/route":
                self._json(route.mark(str(b.get("id") or ""), str(b.get("status") or ""), b.get("answer"), b.get("expected")))
            elif p == "/api/ask":
                q = (b.get("q") or "").strip()
                if not q:
                    raise app.ActionError("说一句再查")
                self._json(duty.ask(q, record=b.get("record") is not False))
            elif p == "/api/forgot":
                q = (b.get("q") or "").strip()
                if not q:
                    raise app.ActionError("说一句再查")
                self._json(app.forgot(q))
            else:
                self._json({"ok": False, "error": "not found"}, 404)
        except dispatch.Busy as e:
            self._json({"ok": False, "error": str(e)}, 409)
        except dispatch.DispatchError as e:
            self._json({"ok": False, "error": str(e)}, 503)
        except (app.ActionError, app.ChaoxiError) as e:
            self._json({"ok": False, "error": str(e)}, 400 if isinstance(e, app.ActionError) else 409)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._json({"ok": False, "error": f"服务出错：{e}"}, 500)


def main(argv=None) -> int:
    cfg = xlys.load_config()
    port = int((argv or sys.argv[1:] or [cfg.get("port", 47817)])[0])
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    print(f"心里有数 · http://127.0.0.1:{port} · 数据目录 {xlys.data_dir()}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
