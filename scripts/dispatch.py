#!/usr/bin/env python3
"""心里有数 · 一键交给 AI：把一件事派给后台 Agent 起草／准备，做完由 Agent 自己登记回来。

状态存在 $DATA/dispatch.json：{条目 id: {status, started, finished, result_path, session, error, runner, note, title}}
  status ∈ idle | running | done | failed；running 超过 60 分钟没有回执，显示为 failed（超时）。
派单记录追加到 $DATA/dispatch-log.jsonl。

运行器（config.json 的 dispatch，缺省 runner=claude）：
  orca    orca agent launch --agent <agent> --worktree path:<cwd> --prompt <text> --json
          同一个目录在 Orca 里对应不止一个工作区时 path: 会有歧义，用 dispatch.worktree 写明确的选择器（id:…）
          会话作为一个标签页出现在 Orca 里，想看随时点进去
  claude  无头 claude -p <prompt> 子进程兜底
测试一律用 fake：环境变量 XLYS_DISPATCH_FAKE=<脚本>。测试环境（设了 XLYS_DATA_DIR / XLYS_NOW，或载入了 unittest）
里没有 fake 就报错，绝不启动真实 Agent（XLYS_DISPATCH_REAL=1 才放行）。

回执（Agent 做完时调用）：
  python3 scripts/dispatch.py finish --id <id> --result <$DATA/advance 下的路径> [--note <他看完以后要做的那一步>]
  python3 scripts/dispatch.py fail --id <id> --error <原因>
  python3 scripts/dispatch.py show
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import xlys  # noqa: E402

TIMEOUT_MIN = 60
PROMPT_NAME = "dispatch.md"  # 先找 $DATA/prompts/dispatch.md，没有用源码里的通用版
SELF = Path(__file__).resolve()
KEYS = ("status", "started", "finished", "result_path", "session", "error")


class Busy(app.ActionError):
    """同一条正在跑：HTTP 409。"""


class DispatchError(Exception):
    """运行器不可用（包括测试环境里没有 fake）。"""


# ---------------------------------------------------------------- 状态
def load() -> dict:
    return xlys.read_json(xlys.path("dispatch.json")) or {}


def save(d: dict) -> None:
    xlys.write_json(xlys.path("dispatch.json"), d)


def view(rec: dict | None, now: dt.datetime | None = None) -> dict:
    """合同里的 dispatch 对象。running 超时按 failed 显示。"""
    if not rec:
        return {"status": "idle", "started": None, "finished": None, "result_path": None, "session": None, "error": None}
    out = {k: rec.get(k) for k in KEYS}
    if out["status"] not in ("idle", "running", "done", "failed"):
        out["status"] = "failed"
    started = xlys.parse_time(rec.get("started"))
    if out["status"] == "running" and started and (now or xlys.now()) - started > dt.timedelta(minutes=TIMEOUT_MIN):
        out["status"] = "failed"
        out["error"] = f"超时：{TIMEOUT_MIN} 分钟没有回执"
    return out


def _log(**row) -> None:
    xlys.append_jsonl(xlys.path("dispatch-log.jsonl"), {"at": xlys.iso(), **row})


def _cfg() -> dict:
    d = {"runner": "claude", "agent": "claude", "model": None, "effort": None, "cwd": str(xlys.SRC_DIR)}
    d.update(xlys.load_config().get("dispatch") or {})
    return d


# ---------------------------------------------------------------- 提示词
def _finish_cmd() -> str:
    env = f"XLYS_DATA_DIR={json.dumps(str(xlys.data_dir()))} " if os.environ.get("XLYS_DATA_DIR") else ""
    return f"{env}python3 {json.dumps(str(SELF))}"


def render_prompt(e: dict, note: str | None) -> str:
    a = e.get("advance") or {}
    basis = [x for x in (e.get("src") and f"来源：{e['src']}", e.get("ref") and f"出处：{e['ref']}",
                         e.get("quote") and f"原话：{e['quote']}", e.get("note") and f"补充：{e['note']}",
                         e.get("parts") and "合并了这几条：" + "；".join(e["parts"])) if x]
    out_dir = xlys.path("advance", "x").parent
    fields = {
        "id": e["id"], "title": e["title"], "when": e.get("when") or "没定日期",
        "did": a.get("did") or "（还没有推进记录）", "you": a.get("you") or "（没写）",
        "blocked": a.get("blocked") or "（没有）", "artifact": a.get("artifact") or "（没有）",
        "basis": "\n".join(f"- {x}" for x in basis) or "- （没有记录）",
        "note": (note or "").strip() or "（没有）", "out_dir": str(out_dir), "data": str(xlys.data_dir()),
        "finish": f"{_finish_cmd()} finish --id {e['id']} --result <结果文件的绝对路径> --note \"<他看完以后要做的那一步>\"",
        "fail": f"{_finish_cmd()} fail --id {e['id']} --error \"<一句话原因>\"",
        "now": xlys.now().strftime("%Y-%m-%d %H:%M"),
    }
    text = xlys.prompt_file(PROMPT_NAME).read_text(encoding="utf-8")
    for k, v in fields.items():
        text = text.replace("{{" + k + "}}", str(v))
    return text


# ---------------------------------------------------------------- 运行器
def _in_test() -> bool:
    if os.environ.get("XLYS_DISPATCH_REAL") == "1":
        return False
    return bool(os.environ.get("XLYS_DATA_DIR") or os.environ.get("XLYS_NOW") or "unittest" in sys.modules)


def command(cfg: dict, prompt: str) -> tuple[str, list]:
    """返回 (方式, argv)。方式 ∈ fake | orca | claude。测试环境里没有 fake 一律拒绝。"""
    runner = cfg.get("runner") or "claude"
    model, effort, cwd = cfg.get("model"), cfg.get("effort"), cfg.get("cwd") or str(xlys.SRC_DIR)
    if runner == "orca":
        argv = [xlys.load_config().get("orca_bin") or "orca", "agent", "launch", "--agent", cfg.get("agent") or "claude",
                "--worktree", cfg.get("worktree") or f"path:{cwd}", "--prompt", prompt, "--json"]
        if model:
            argv += ["--model", model] + (["--effort", effort] if effort else [])
    elif runner == "claude":
        argv = [cfg.get("claude_bin") or xlys.find_tool("claude") or "claude", "-p", prompt, "--add-dir", str(xlys.data_dir()),
                "--permission-mode", "acceptEdits", "--allowedTools", f"Bash(python3 {SELF}:*)"]
        if model:
            argv += ["--model", model]
    else:
        raise DispatchError(f"不认识的运行器：{runner}（只支持 orca / claude）")
    fake = os.environ.get("XLYS_DISPATCH_FAKE")
    if fake:
        return "fake", [sys.executable, fake, json.dumps({"runner": runner, "argv": argv, "cwd": cwd}, ensure_ascii=False)]
    if _in_test():
        raise DispatchError("测试环境里没有 fake 运行器（XLYS_DISPATCH_FAKE），拒绝启动真实 Agent")
    return runner, argv


def _session_of(out: str) -> str | None:
    try:
        j = json.loads(out)
    except (json.JSONDecodeError, TypeError):
        return None
    stack = [j]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            for k in ("session", "sessionId", "handle", "terminalHandle", "tabId", "operationId"):
                if isinstance(x.get(k), str) and x[k]:
                    return x[k]
            stack += list(x.values())
        elif isinstance(x, list):
            stack += x
    return None


def _launch(iid: str, started: str, kind: str, argv: list, cwd: str) -> dict:
    """同步的（fake / orca 立即返回）给回执；claude 子进程在后台等它结束。"""
    if kind == "claude":
        logf = xlys.path("dispatch", f"{iid}-{xlys.stamp()}.log")
        fh = open(logf, "w", encoding="utf-8")
        p = subprocess.Popen(argv, cwd=cwd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)

        def wait():
            rc = p.wait()
            fh.close()
            rec = load().get(iid) or {}
            if rec.get("status") == "running" and rec.get("started") == started:
                fail(iid, f"claude 退出码 {rc}" if rc else "Agent 结束了，但没有登记结果")
        threading.Thread(target=wait, daemon=True).start()
        return {"ok": True, "session": f"pid:{p.pid}", "out": str(logf)}
    try:
        p = subprocess.run(argv, cwd=cwd if Path(cwd).is_dir() else None, capture_output=True, text=True, timeout=90)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"启动失败：{e}"[:300]}
    if p.returncode != 0:
        return {"ok": False, "error": ((p.stderr or p.stdout or "").strip() or f"退出码 {p.returncode}")[:300]}
    return {"ok": True, "session": _session_of(p.stdout), "out": (p.stdout or "")[:2000]}


def start(iid: str, note: str | None = None) -> dict:
    import brief  # noqa: PLC0415
    with app.LOCK:
        e = brief.find_entry(iid)
        if not e:
            raise app.ActionError(f"找不到这件没了结的事：{iid}")
        recs = load()
        if view(recs.get(iid))["status"] == "running":
            raise Busy("这件已经交给 AI 在做了，等它回来或者 60 分钟后再派")
        cfg = _cfg()
        kind, argv = command(cfg, render_prompt(e, note))
        started = xlys.iso()
        recs[iid] = {"status": "running", "started": started, "finished": None, "result_path": None, "session": None,
                     "error": None, "runner": cfg.get("runner") or "claude", "via": kind, "note": note, "title": e["title"]}
        save(recs)
    r = _launch(iid, started, kind, argv, cfg.get("cwd") or str(xlys.SRC_DIR))
    with app.LOCK:
        recs = load()
        rec = recs.get(iid) or {}
        if rec.get("started") == started and rec.get("status") == "running":
            if r["ok"]:
                rec["session"] = r.get("session")
            else:
                rec.update(status="failed", finished=xlys.iso(), error=r["error"])
            recs[iid] = rec
            save(recs)
    _log(id=iid, event="start", runner=rec.get("runner"), via=kind, result="launched" if r["ok"] else "failed",
         session=r.get("session"), error=r.get("error"))
    return brief.build()


# ---------------------------------------------------------------- 回执
def finish(iid: str, result: str, note: str | None = None) -> dict:
    base = xlys.path("advance", "x").parent.resolve()
    p = Path(result).expanduser().resolve()
    if base not in p.parents or not p.is_file():
        raise app.ActionError(f"结果要存成 {base}/ 里的一个文件，现在是：{result}")
    with app.LOCK:
        recs = load()
        rec = recs.get(iid)
        if not rec:
            raise app.ActionError(f"没有派过这件事：{iid}")
        again = rec.get("status") == "done" and rec.get("result_path") == str(p)
        rec.update(status="done", finished=xlys.iso(), result_path=str(p), error=None, result_note=note)
        recs[iid] = rec
        save(recs)
        if not again:
            _note_back(iid, p, note)
    _log(id=iid, event="finish", runner=rec.get("runner"), result=str(p), note=note)
    return rec


def _note_back(iid: str, p: Path, note: str | None) -> None:
    """把该条 advance 改成“草稿在哪、你只需看一眼然后做什么”。下一轮扫描按 extract.md 保留它。"""
    np = xlys.path("duty-notes.json")
    notes = xlys.read_json(np) or {"generated": None, "by": "ai", "bundles": [], "advance": {}, "fresh": []}
    adv = notes.setdefault("advance", {}).setdefault(iid, {})
    t = xlys.now()
    stamp = f"{t.month}/{t.day} {t:%H:%M}"
    adv["did"] = ((adv.get("did") or "").rstrip("。") + "。" if adv.get("did") else "") + f"{stamp} 交给 AI 起草好了：{p.name}。"
    adv["you"] = f"打开 {p.name} 看一眼，然后{note.strip().rstrip('。')}。" if (note or "").strip() else \
        f"打开 {p.name} 看一眼，没问题就照原来那一步做完。"
    adv["artifact"] = str(p)
    adv["dispatched"] = {"at": xlys.iso(t), "result": str(p)}
    xlys.write_json(np, notes)


def fail(iid: str, error: str) -> dict:
    with app.LOCK:
        recs = load()
        rec = recs.get(iid)
        if not rec:
            raise app.ActionError(f"没有派过这件事：{iid}")
        rec.update(status="failed", finished=xlys.iso(), error=(error or "没说原因")[:300])
        recs[iid] = rec
        save(recs)
    _log(id=iid, event="fail", runner=rec.get("runner"), error=rec["error"])
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dispatch.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("finish")
    f.add_argument("--id", required=True)
    f.add_argument("--result", required=True)
    f.add_argument("--note")
    g = sub.add_parser("fail")
    g.add_argument("--id", required=True)
    g.add_argument("--error", required=True)
    sub.add_parser("show")
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if a.cmd == "finish":
            r = finish(a.id, a.result, a.note)
        elif a.cmd == "fail":
            r = fail(a.id, a.error)
        else:
            r = {k: view(v) for k, v in load().items()}
    except app.ActionError as e:
        print(f"没登记上：{e}", file=sys.stderr)
        return 2
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
