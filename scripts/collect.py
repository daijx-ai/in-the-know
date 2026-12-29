#!/usr/bin/env python3
"""确定性来源采集：朝夕、录音（飞书妙记）、学校资料目录、助理目录与待决清单、邮箱（本机「邮件」应用索引）。不调用 AI，不读微信，全程只读。

用法：python3 scripts/collect.py [--only chaoxi,minutes,files,assistant,mail,chats,company,xxt]
产物（都在本机数据目录）：raw/<来源>/<时间>.json、candidates/<时间>-collect.json、scanlog.jsonl 每来源一行。
失败的来源写 state=fail 和原因，不沿用旧数字。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import xlys  # noqa: E402

def guess_dom(text: str, hints: list | None = None) -> str:
    """按 config.json 的 dom_hints 猜领域；都不中算“个人”。"""
    for dom, pat in (hints if hints is not None else xlys.load_config().get("dom_hints") or []):
        try:
            if re.search(pat, text, re.I):
                return dom
        except re.error:
            continue
    return "个人"


def run_json(cmd: list, stdin: str | None = None, timeout: int = 60) -> dict:
    p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
    out = p.stdout.strip()
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        raise RuntimeError(f"返回不是 JSON（exit {p.returncode}）：{(out or p.stderr)[:200]}")


# ---------------------------------------------------------------- 朝夕
def _chaoxi_back(cfg: dict, today: dt.date) -> dt.date:
    """往回看到哪天：平时看前几天；电脑关了好几天就从上次读到朝夕的那天接上（朝夕一次最多查 31 天）。"""
    last = next((t for r in reversed(xlys.read_jsonl(xlys.path("scanlog.jsonl")))
                 if r.get("source") == "chaoxi" and r.get("state") == "ok" and (t := xlys.parse_time(r.get("finished")))), None)
    gap = (today - last.astimezone(xlys.TZ).date()).days if last else 0
    return today - dt.timedelta(days=max(int(cfg.get("chaoxi_back_days", 3)), min(gap, 31 - int(cfg.get("chaoxi_days", 7)))))


def _chaoxi_row(s: dict, day: str, skipped: set) -> dict | None:
    """日程里的一行 → 这件一次性的事现在什么样。跳过、暂定、重复的，或者字段对不上的，都不算证据。"""
    item_id = s.get("id")
    if (not item_id or item_id in skipped or s.get("date") != day or s.get("tentative") is not False
            or s.get("feishu_readonly") is not False or not isinstance(s.get("completed"), bool)
            or s.get("repeat_rule") != "none" or not str(s.get("occurrence_id") or "").startswith(f"{item_id}:")):
        return None
    return {k: s.get(k) for k in ("time", "completed", "revision", "occurrence_id", "repeat_rule")} | {"item_id": item_id, "date": day}


def collect_chaoxi(cfg: dict, ts: str) -> tuple[list, dict, dict]:
    started = xlys.iso()
    today = xlys.now().date()
    to = today + dt.timedelta(days=cfg.get("chaoxi_days", 7) - 1)
    back = _chaoxi_back(cfg, today)   # 前几天没勾的，第二天早上问一句
    led, st = app.load_ledger(), app.load_state()
    items = app.all_items(led, st)
    # 排进过朝夕的：这次该核对的先记成“没核实”，读到了再填。merge 按键更新，缺失也须覆盖旧的勾选。
    # 从原始记录里取：在朝夕里删掉的那条也接着看，他恢复了就跟回来。
    sched = {}
    for iid, sc in ((xlys.read_json(xlys.path("state.json")) or {}).get("sched") or {}).items():
        sc = st["sched"].get(iid, sc)
        near = back.isoformat() <= (sc.get("date") or "") <= to.isoformat()
        open_ = iid in items and iid not in st["skip"] and not app.is_done(items[iid], st, led)[0]
        if app.sched_key(sc) and (near or open_):
            sched[app.sched_key(sc)] = (iid, sc)
    links = {key: {"date": sc.get("date"), "completed": None, "observed_at": started} for key, (_, sc) in sched.items()}
    try:
        q = run_json([cfg["chaoxi_bin"], "--query", *cfg.get("chaoxi_args", [])],
                     json.dumps({"from": back.isoformat(), "to": to.isoformat()}), timeout=30)
        if q.get("ok") is not True:
            raise RuntimeError(q.get("error") or "朝夕返回 ok=false")
    except Exception as e:  # noqa: BLE001
        return [], links, xlys.scanlog_row("chaoxi", started, "fail", note=f"朝夕 --query 失败：{e}")
    q["_meta"] = {"scanned": xlys.iso(), "from": back.isoformat(), "to": to.isoformat()}
    xlys.write_json(xlys.path("raw", "chaoxi", f"{ts}.json"), q)
    cands = []
    n_sched = 0
    n_past = 0
    rows = {}      # 编号 → 朝夕里现在什么样；None = 这次看不准
    asked = set()  # 这次已经按“没勾”收进来的
    for d in q.get("days", []):
        skipped = {r.get("id") for r in d.get("skipped", [])}
        for s in d.get("schedule", []):
            item_id = s.get("id")
            crid = s.get("capture_request_id") or ""
            fact = _chaoxi_row(s, d.get("date"), skipped)
            for key in {f"cx:{item_id}", crid} - {""}:
                rows[key] = None if key in rows else fact   # 同一条出现两次：说不清是哪次
            if not d.get("date") or item_id in skipped:
                continue
            if d["date"] >= today.isoformat():
                n_sched += 1
            elif fact and not fact["completed"] and not crid.startswith("xlys-"):
                # 2026-11-25：朝夕顶部只提醒当天过点的事；更早那几天没勾的一次性日程，交给这里第二天早上问一句
                n_past += 1
                asked.add(item_id)
                cands.append(_chaoxi_cand(fact, s["title"], s.get("note"), "朝夕里那天没勾", "你排在朝夕里，那天过了还没勾"))
    for c in q.get("checklist", []):
        crid = c.get("capture_request_id") or ""
        fact = {"item_id": c["id"], "date": None, "time": None, "completed": c.get("completed"),
                "revision": c.get("revision"), "checklist": True}
        rows[f"cx:{c['id']}"] = fact
        if crid.startswith("xlys-"):
            rows[crid] = fact
            links.setdefault(crid, {**fact, "observed_at": started})
            continue
        asked.add(c["id"])
        cands.append({
            "source": "chaoxi", "source_ref": f"清单·{c['id']}", "quote": c["title"][:60], "title": c["title"],
            "type": "do", "dom": guess_dom(c["title"] + c.get("note", "")), "due": None, "due_note": "",
            "change": None, "whose": "mine", "reason": "你自己记在朝夕清单里", "confidence": 0.95, "by": "rule",
            "completed": bool(c.get("completed")),
            "chaoxi": {"item_id": c["id"], "revision": c.get("revision"), "kind": "checklist"},
        })

    def look(key: str, target: dict) -> dict:
        """这次查到的优先；没查到的（改到很远、或者删了）按编号单独看一眼。看不准返回 {}。"""
        if key in rows:
            return rows[key] or {}
        try:
            loc = app.chaoxi_peek(target, cfg)
        except app.ChaoxiError:
            return {}
        if loc is None:
            return {"gone": True} if rows else {}   # 朝夕里这次一条都没有：更像是换了数据，不能当成他全删了
        if loc["repeat"] != "none" or loc["tentative"] or loc["readonly"]:
            return {}
        return {k: loc.get(k) for k in ("item_id", "date", "time", "completed", "revision", "occurrence_id", "checklist")} | {"repeat_rule": "none"}

    for key, (iid, sc) in sched.items():
        fact = look(key, {"item_id": sc["item_id"]} if sc.get("item_id") else {"capture_request_id": sc["request_id"]})
        if fact.get("gone") and app.scheduled_completion(iid, st, led):
            links.pop(key)   # 勾过之后才删的：还是做完了
        else:
            links[key].update(fact)
    # 总账里从朝夕来的事：他在朝夕里补勾、改了时间、给清单加了日期、删掉了，都跟上
    for it in led["items"].values():
        cx = it.get("chaoxi") or {}
        item_id = cx.get("item_id")
        if not item_id or item_id in asked:
            continue
        if f"cx:{item_id}" not in rows and (it["id"] in st["skip"] or app.is_done(it, st, led)[0]):
            continue
        fact = look(f"cx:{item_id}", {"item_id": item_id})
        if fact.get("gone"):
            ref = f"清单·{item_id}" if cx.get("kind") != "schedule" else f"日程·{cx.get('occurrence_id')}"
            cands.append({"source": "chaoxi", "source_ref": ref, "title": it["title"], "type": it["type"], "dom": it.get("dom"), "due": None,
                          "whose": "mine", "by": "rule", "completed": True, "gone": True, "chaoxi": cx})
        elif fact.get("occurrence_id"):
            c = _chaoxi_cand(fact, it["title"], None, "朝夕里排在这天", "你排在朝夕里")
            if it["source"] != "chaoxi":
                c["due"] = None   # 别处来的事有自己的截止，朝夕里哪天做不改它
            cands.append(c)
    open_n = sum(1 for c in cands if not c["completed"])
    row = xlys.scanlog_row("chaoxi", started, "ok",
                           range_=f"{back.month}/{back.day}–{to.month}/{to.day} 日程 · 全部清单",
                           read=f"{n_sched} 条日程 · {len(q.get('checklist', []))} 条清单 · 前 {(today - back).days} 天没勾 {n_past} 条",
                           found=open_n,
                           note="只读 --query；记录了 revision，供之后改动时核对")
    return cands, links, row


def _chaoxi_cand(fact: dict, title: str, note: str | None, due_note: str, reason: str) -> dict:
    return {
        "source": "chaoxi", "source_ref": f"日程·{fact['occurrence_id']}", "quote": title[:60],
        "title": title, "type": "due", "dom": guess_dom(title + (note or "")),
        "due": fact["date"], "due_note": (f"{fact['time']} " if fact.get("time") else "") + due_note,
        "change": None, "whose": "mine", "reason": reason, "confidence": 0.9, "by": "rule", "completed": fact["completed"],
        "chaoxi": {"item_id": fact["item_id"], "occurrence_id": fact["occurrence_id"], "revision": fact.get("revision"),
                   "kind": "schedule", "date": fact["date"], "time": fact.get("time")},
    }


# ---------------------------------------------------------------- 录音（飞书妙记）
START_RE = re.compile(r"开始时间[:：]\s*(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})(?::(\d{2}))?")


def minute_start(desc: str) -> str | None:
    m = START_RE.search(desc or "")
    if not m:
        return None
    y, mo, d, h, mi, s = m.groups()
    return dt.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0), tzinfo=xlys.TZ).isoformat()


def lark(cfg: dict, *args: str, timeout: int = 90) -> dict:
    acct = cfg.get("lark_account")
    cmd = [cfg["lark_cli"], "minutes", *args, *(["--account", acct] if acct else []), "--as", "user"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("飞书请求超时") from None
    try:
        r = json.loads(p.stdout)
    except json.JSONDecodeError:
        r = None
    if p.returncode or not isinstance(r, dict) or r.get("ok") is not True:
        # CLI 失败时常把错误 JSON 写在 stderr。只回传分类，不能把原始链接或令牌写进简报。
        error = r.get("error") if isinstance(r, dict) else p.stdout
        reason = xlys.minutes_error(f"{error} {p.stderr}")
        fallback = f"飞书请求失败（退出码 {p.returncode}）" if p.returncode else "飞书返回的数据不完整"
        raise RuntimeError(reason or fallback)
    return r


def search_minutes(cfg: dict, start: dt.datetime, end: dt.datetime) -> list:
    """实测单个时间窗在 50 段就可能报 has_more=false。满窗二分，边界按妙记编号去重。"""
    found = {}

    def read_window(lo, hi):
        token, seen, rows = None, set(), []
        while True:
            args = ["+search", "--owner-ids", "me", "--start", xlys.iso(lo),
                    "--end", xlys.iso(hi), "--page-size", "30"]
            if token:
                args += ["--page-token", token]
            data = lark(cfg, *args).get("data") or {}
            page = data.get("items")
            if not isinstance(page, list) or not isinstance(data.get("has_more"), bool):
                raise RuntimeError("录音列表或分页信息缺失")
            if any(not item.get("token") for item in page):
                raise RuntimeError("录音编号缺失，无法核对")
            rows.extend(page)
            if len(rows) >= 50:
                if hi - lo <= dt.timedelta(seconds=1):
                    raise RuntimeError("同一秒的录音过多，无法确认已查全")
                mid = lo + dt.timedelta(seconds=int((hi - lo).total_seconds()) // 2)
                # 两个子窗都有自己的翻页游标。父窗已经见过的记录同样不能丢。
                read_window(lo, mid)
                read_window(mid, hi)
                break
            if not data["has_more"]:
                break
            token = data.get("page_token")
            if not page or not token or token in seen:
                raise RuntimeError("录音列表分页中断，未能查全")
            seen.add(token)
        for item in rows:
            found.setdefault(item["token"], item)

    read_window(start, end)
    return list(found.values())


def classify_todo(text: str, names=None) -> tuple[str, str]:
    names = xlys.load_config().get("me_names", []) if names is None else names
    generic = re.compile(r"(?:说话人|发言人|speaker)\s*\d*|所有人|全体成员|大家|all", re.I)
    ats = re.findall(r"[@＠]\s*((?:说话人|发言人|speaker)\s*\d+|[\w·-]+)", text, re.I)
    for name in ats:
        if name in names and not generic.fullmatch(name):
            return "mine", f"妙记待办点名 @{name}，按分工跟进，未确认本人承诺"
    if ats and not any(generic.fullmatch(a) for a in ats):
        return "others", f"AI 摘要提到了 {ats[0]}，归属未确认"
    return "unsure", "飞书妙记 AI 摘要，说话人待核，尚未确认是你的待办"


def collect_minutes(cfg: dict, ts: str) -> tuple[list, dict]:
    started = xlys.iso()
    today = xlys.now().date()
    start = today - dt.timedelta(days=cfg.get("minutes_days", 7))
    try:
        items = search_minutes(cfg, dt.datetime.combine(start, dt.time(), xlys.TZ),
                               dt.datetime.combine(today + dt.timedelta(days=1), dt.time(), xlys.TZ))
        minutes = []
        for it in items:
            info = (it.get("display_info") or "").split("\n")[0].strip()
            desc = (it.get("meta_data") or {}).get("description") or it.get("display_info") or ""
            minutes.append({"token": it["token"], "title": info, "start": minute_start(desc),
                            "link": (it.get("meta_data") or {}).get("app_link")})
        # 按 token 缓存 todo；刚上传不久（48h 内）且还没有 todo 的再拉一次
        cache_dir = xlys.path("cache", "minutes", "x").parent
        need = []
        for m in minutes:
            c = xlys.read_json(cache_dir / f"{m['token']}.json")
            st = xlys.parse_time(m["start"])
            fresh = st and (xlys.now() - st).total_seconds() < 48 * 3600
            if c is None or (not c.get("todos") and fresh):
                need.append(m["token"])
        fetched = 0
        for i in range(0, len(need), 10):
            batch = need[i:i + 10]
            r = lark(cfg, "+detail", "--minute-tokens", ",".join(batch), "--todo", timeout=180)
            details = (r.get("data") or {}).get("minutes") or []
            if (len(details) != len(batch) or {m.get("minute_token") for m in details} != set(batch)
                    or any(m.get("error") for m in details)):
                raise RuntimeError("部分录音未返回待办详情，无法确认已查全")
            for mm in details:
                todos = [t.get("content", "") for t in ((mm.get("artifacts") or {}).get("todos") or [])]
                xlys.write_json(cache_dir / f"{mm['minute_token']}.json",
                                {"token": mm["minute_token"], "title": mm.get("title"), "todos": todos, "fetched": xlys.iso()})
                fetched += 1
    except Exception as e:  # noqa: BLE001
        reason = str(e) if isinstance(e, RuntimeError) else "无法读取飞书返回的数据"
        return [], xlys.scanlog_row("minutes", started, "fail", note=reason)

    cands, snap = [], []
    n_todo = 0
    for m in minutes:
        c = xlys.read_json(cache_dir / f"{m['token']}.json") or {"todos": []}
        rows = []
        for i, text in enumerate(c.get("todos") or []):
            n_todo += 1
            ref = f"{m['token']}·{m['title']}·{i}"
            whose, reason = classify_todo(text, cfg.get("me_names", []))
            head = text.split("：")[0].strip()
            rows.append({"source_ref": ref, "content": text, "basis": "飞书妙记 AI 摘要，说话人待核，未确认"})
            cands.append({
                "source": "minutes", "source_ref": ref, "quote": text[:60], "title": head[:40] or text[:40],
                "type": "do", "dom": guess_dom(text + m["title"]), "due": None, "due_note": "", "change": None,
                "whose": whose, "reason": reason, "confidence": 0.85 if whose == "mine" else 0.3,
                "mention": whose == "mine", "by": "rule",
                "rec": m["title"], "rec_start": m["start"],
            })
        snap.append({**m, "todos": rows})
    xlys.write_json(xlys.path("raw", "minutes", f"{ts}.json"), {"scanned": xlys.iso(), "minutes": snap})
    xlys.write_json(xlys.path("raw", "minutes", "latest.json"), {"scanned": xlys.iso(), "minutes": snap})
    starts = sorted(m["start"] for m in minutes if m["start"])
    latest = xlys.parse_time(starts[-1]) if starts else None
    note = (f"最新一段开始于 {latest:%m/%d %H:%M}" if latest else
            "没有可核实的录音开始时间" if minutes else "本次查询未找到录音")
    note += f"；本次获取 {fetched} 段待办详情，其余用缓存。"
    rng = f"{start:%m/%d} – {today:%m/%d} · {len(minutes)} 段"
    row = xlys.scanlog_row("minutes", started, "ok", range_=rng, read=f"{n_todo} 条 AI 提取的待办",
                           found=len(cands), note=note, window_checked=True)
    return cands, row


# ---------------------------------------------------------------- 学校资料目录
DOC_EXT = {".docx", ".pptx", ".pdf", ".xlsx", ".doc", ".ppt"}


def strip_markers(name: str, markers: list) -> str:
    base = name
    for m in markers:
        base = base.replace(m, "")
    base = re.sub(r"\.[A-Za-z0-9]+$", "", base)
    return re.sub(r"[-_ ]+$", "", re.sub(r"[-_ ]{2,}", "-", base)).strip("-_ ")


def collect_files(cfg: dict, ts: str) -> tuple[list, dict]:
    started = xlys.iso()
    markers = cfg.get("file_markers", [])
    recent_h = cfg.get("file_recent_hours", 48)
    cands, listing, missing = [], [], []
    for root in cfg.get("school_dirs", []):
        rp = Path(root)
        if not rp.is_dir():
            missing.append(root)
            continue
        for p in sorted(rp.rglob("*")):
            rel = p.relative_to(rp)
            if any(part.startswith(".") for part in rel.parts) or len(rel.parts) > 2:
                continue
            st = p.stat()
            mtime = dt.datetime.fromtimestamp(st.st_mtime, xlys.TZ)
            listing.append({"root": root, "rel": str(rel), "dir": p.is_dir(), "mtime": mtime.isoformat(timespec="seconds"), "size": st.st_size})
            hit = [m for m in markers if m in p.name]
            if hit:
                base = strip_markers(p.name, markers)
                dup = next((c for c in cands if c["source"] == "files" and c.get("base") == base), None)
                if dup:  # 同名文件在几个文件夹里各有一份：算一件，路径都记下
                    dup["quote"] = (dup["quote"] + f"；另一份在 {rel.parent}")[:60]
                    continue
                cands.append({
                    "base": base,
                    "source": "files", "source_ref": str(Path(root).name) + "/" + base,
                    "quote": f"文件名标注：{'、'.join(hit)}（{mtime.strftime('%m/%d %H:%M')}）", "title": f"「{base}」{'、'.join(hit)}",
                    "type": "do", "dom": "学校", "due": None, "due_note": "", "change": None, "whose": "mine",
                    "reason": f"文件名里还标着“{'、'.join(hit)}”", "confidence": 0.8, "by": "rule", "file": str(p),
                })
            elif p.is_file() and p.suffix.lower() in DOC_EXT and (xlys.now() - mtime).total_seconds() < recent_h * 3600:
                cands.append({
                    "source": "files", "source_ref": str(Path(root).name) + "/" + str(rel),
                    "quote": f"{mtime.strftime('%m/%d %H:%M')} 新生成或改过", "title": f"看一下新交回的：{p.stem}",
                    "type": "ai", "dom": "学校", "due": None, "due_note": "", "change": None, "whose": "mine",
                    "reason": f"{recent_h} 小时内新生成或改过的文档，可能是 AI 交回等你验收", "confidence": 0.5, "by": "rule",
                    "file": str(p),
                })
    xlys.write_json(xlys.path("raw", "files", f"{ts}.json"), {"scanned": xlys.iso(), "files": listing, "missing": missing})
    n = sum(1 for x in listing if not x["dir"])
    if missing and not listing:
        return [], xlys.scanlog_row("files", started, "fail", note=f"目录不存在或读不到：{'、'.join(missing)}")
    row = xlys.scanlog_row("files", started, "warn" if missing else "ok",
                           range_="、".join(Path(r).name for r in cfg.get("school_dirs", [])), read=f"{n} 个文件",
                           found=len(cands),
                           note=("按文件名里的“" + " / ".join(markers) + "”和最近修改时间识别；只读元数据") +
                                (f"；读不到：{'、'.join(missing)}" if missing else ""))
    return cands, row


# ---------------------------------------------------------------- 助理目录与待决清单
STEP_RE = re.compile(r"^\s*(?:[-*]|\d+[.、)])\s+(.*\S)\s*$")
TABLE_DUE_RE = re.compile(r"^(?:(\d{4})-)?(\d{1,2})-(\d{1,2})$")
EMPTY_STEP_EXACT_RE = re.compile(
    r"^(?:[（(]\s*)?(?:无|暂无|没有|暂无待办|无待办|暂无下一步|无下一步|暂无安排|无安排|none|n/a|-+|—+)(?:\s*[）)])?[。！!？?；;，,\s]*$",
    re.I,
)
EMPTY_STEP_PREFIX_RE = re.compile(r"^(?:无|暂无|暂无待办|无待办|暂无下一步|无下一步)[。，、；：:!！\s]+(.+)$")
MIXED_ACTION_RE = re.compile(r"(?:但是|但|不过|仍需|记得|务必|先去|改期|截止|提交|补交|更新|联系|发送|确认)")


def is_empty_next_step(s: str) -> bool:
    """只过滤纯“无／暂无／无。……”占位说明；含转折或具体动作的混合段落保留。"""
    t = (s or "").strip()
    if not t or EMPTY_STEP_EXACT_RE.match(t):
        return True
    m = EMPTY_STEP_PREFIX_RE.match(t)
    return bool(m and not MIXED_ACTION_RE.search(m.group(1)))


def md_plain(s: str) -> str:
    """去掉 Markdown 记号，只留人读的字。"""
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s or "")
    return re.sub(r"\s+", " ", re.sub(r"[`*]", "", s)).strip()


def clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


def table_due(raw: str, today: dt.date) -> str | None:
    """待决清单“到期”一栏：11-23 或 2026-11-23；写“无”或别的字就是没有日期。"""
    m = TABLE_DUE_RE.match((raw or "").strip())
    if not m:
        return None
    y, mo, d = m.groups()
    try:
        due = dt.date(int(y) if y else today.year, int(mo), int(d))
    except ValueError:
        return None
    if not y and (today - due).days > 180:   # 没写年份、又早了半年以上：是明年的
        due = due.replace(year=today.year + 1)
    return due.isoformat()


def parse_decisions(text: str, today: dt.date) -> list:
    rows, inside = [], False
    header = False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.strip() == "## 待定"
            continue
        if not inside or not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip()[1:].removesuffix("|").split("|")]
        if len(cells) >= 5 and cells[1] == "事项" and cells[-1] == "到期":
            header = True
            continue
        if cells and all(re.fullmatch(r":?-+:?", c) for c in cells):
            continue
        if len(cells) < 5 or not cells[0].isdigit() or not cells[1]:
            raise ValueError("待定表有残缺的行，请检查编号、事项和到期栏")
        rows.append({"n": int(cells[0]), "title": md_plain(cells[1]), "default": md_plain(cells[3]),
                     "due": table_due(cells[-1], today)})
    if not header:
        raise ValueError("没有读到完整的待定表头，请检查事项和到期栏")
    return rows


def parse_next_steps(text: str) -> tuple[str, list]:
    """事项卡 README：返回（标题，“## 下一步”里的每一条）。有列表按条拆，没有就整段算一条。"""
    title, lines, inside = "", [], False
    for line in text.splitlines():
        if line.startswith("# ") and not title:
            title = md_plain(line[2:])
        if line.startswith("## "):
            inside = line.strip() == "## 下一步"
            continue
        if inside:
            lines.append(line)
    steps = [s for s in (md_plain(m.group(1)) for m in (STEP_RE.match(x) for x in lines) if m)
             if not is_empty_next_step(s)]
    if not steps and not any(STEP_RE.match(x) for x in lines):
        para = md_plain(" ".join(x.strip() for x in lines if x.strip()))
        steps = [para] if para and not is_empty_next_step(para) else []
    return title, steps


def collect_assistant(cfg: dict, ts: str) -> tuple[list, dict]:
    started = xlys.iso()
    a = cfg.get("assistant") or {}
    today = xlys.now().date()
    cands, notes, parts_ok = [], [], set()
    prev = (xlys.read_json(xlys.path("raw", "assistant", "latest.json")) or {}).get("refs") or {}
    # 一张卡整份没读到时，不能用其他卡的读取成功来证明它的下一步已了结。
    unread = {old["file"] for ref, old in prev.items() if ref.startswith("事项卡·") and old.get("file")}
    n_dec = n_cards = n_steps = 0
    if a.get("decisions"):
        try:
            text = Path(a["decisions"]).read_text(encoding="utf-8")
            if "## 待定" not in text:
                raise ValueError("里面没有“## 待定”这一节")
            for r in parse_decisions(text, today):
                n_dec += 1
                cands.append({
                    "source": "assistant", "source_ref": f"待我决定·第{r['n']}项", "title": clip("拍板：" + r["title"], 46),
                    "quote": clip("建议：" + r["default"], 60), "type": "decide", "dom": a.get("decisions_dom") or "AI",
                    "due": r["due"], "due_note": "", "change": None, "whose": "mine",
                    "reason": "写在待决清单里，等你一句话", "confidence": 0.95, "by": "rule", "completed": False,
                    "file": str(a["decisions"]),
                })
            parts_ok.add("待我决定")
        except Exception as e:  # noqa: BLE001
            notes.append(f"待决清单读不到：{e}")
    if a.get("cards_root"):
        root = Path(a["cards_root"])
        if root.is_dir():
            for readme in sorted(root.glob("*/*/README.md")):
                area, card = readme.parent.parent.name, readme.parent.name
                if area.startswith("."):
                    continue
                try:
                    text = readme.read_text(encoding="utf-8")
                except (OSError, UnicodeError):
                    unread.add(str(readme))
                    continue
                if str(readme) in unread and not re.search(r"^## 下一步\s*$", text, re.M):
                    continue
                unread.discard(str(readme))
                title, steps = parse_next_steps(text)
                n_cards += 1
                for s in steps:
                    n_steps += 1
                    key = hashlib.sha1(xlys.norm(s).encode("utf-8")).hexdigest()[:8]
                    cands.append({
                        "source": "assistant", "source_ref": f"事项卡·{area}/{card}·{key}",
                        "title": clip(f"{title or card}：{s}", 46), "quote": clip(s, 60), "type": "do",
                        "dom": (a.get("dom_by_area") or {}).get(area, "个人"), "due": None, "due_note": "", "change": None,
                        "whose": "mine", "reason": f"事项卡「{card}」写的下一步", "confidence": 0.9, "by": "rule",
                        "completed": False, "file": str(readme),
                    })
            if unread:
                notes.append(f"{len(unread)} 张事项卡没读到完整的下一步，保留原记录")
            parts_ok.add("事项卡")
        else:
            notes.append(f"助理目录不存在：{root}")
    if not parts_ok:
        return [], xlys.scanlog_row("assistant", started, "fail", note="；".join(notes) or "config 里没有填 decisions 和 cards_root")
    # 上次有、这次没有了的：那一行已经拍板挪走，或那条下一步已经从卡片上拿掉 → 记为来源侧已完成（只报一次）
    current = {c["source_ref"]: {k: c[k] for k in ("title", "quote", "type", "dom", "reason", "file")} for c in cands}
    closed = 0
    for ref, old in prev.items():
        if ref in current or ref.split("·")[0] not in parts_ok or old.get("file") in unread:
            if ref not in current:
                current[ref] = old   # 这一部分这次没读到：原样带到下次，不当成做完
            continue
        closed += 1
        cands.append({"source": "assistant", "source_ref": ref, "due": None, "due_note": "", "change": None,
                      "whose": "mine", "confidence": 0.95, "by": "rule", "completed": True, **old})
    snap = {"scanned": xlys.iso(), "refs": current}
    xlys.write_json(xlys.path("raw", "assistant", f"{ts}.json"), snap)
    xlys.write_json(xlys.path("raw", "assistant", "latest.json"), snap)
    row = xlys.scanlog_row("assistant", started, "warn" if notes else "ok",
                           range_=f"待决清单 · {n_cards} 张事项卡", read=f"{n_dec} 项待决 · {n_steps} 条下一步",
                           found=n_dec + n_steps,
                           note="只读 Markdown；" + (f"这次有 {closed} 条从来源里消失，记为已了结；" if closed else "") + "；".join(notes))
    return cands, row


# ---------------------------------------------------------------- 邮箱（本机「邮件」应用的索引，只读）
# 文件夹名（URL 最后一段，解码后小写）怎么归类。Gmail 的收件箱／已发送是“标签”（labels 表），
# 邮件本身挂在 All Mail 下；QQ 等普通 IMAP 是一封一个文件夹，同一封可能在几个文件夹里各有一行。
MAIL_INBOX = {"inbox", "收件箱"}
MAIL_SENT = {"sent mail", "sent messages", "sent", "sent items", "已发送", "已发送邮件", "已发邮件"}
MAIL_SKIP = {"trash", "deleted messages", "deleted items", "deleted", "bin", "已删除", "已删除邮件", "垃圾箱",
             "spam", "junk", "junk e-mail", "junk email", "bulk mail", "垃圾邮件",
             "drafts", "draft", "草稿", "草稿箱", "outbox", "发件箱", "sendlater", "send later"}
MAIL_SENSITIVE = [(re.compile(r"(验证码|校验码|动态码|密码|口令|passcode|password|code)(\s*[:：是为]?\s*)(?=[A-Za-z]*\d)[A-Za-z0-9]{4,}", re.I), r"\1\2***"),
                  (re.compile(r"(?<![\d.])\d{6,}(?![\d.])"), "***")]   # 手机号、证件号、长串数字


def mail_box_kind(url: str) -> str:
    u = urllib.parse.urlsplit(url or "")
    name = urllib.parse.unquote(u.path).strip("/").split("/")[-1].strip().lower()
    if u.scheme == "local" and name not in MAIL_INBOX | MAIL_SENT:
        return "skip"   # 本机的 Outbox / SendLater：还没发出去的
    if name in MAIL_SKIP:
        return "skip"
    if name in MAIL_INBOX:
        return "inbox"
    if name in MAIL_SENT:
        return "sent"
    return "other"     # All Mail、Important、自建文件夹：只看它挂了哪些标签


def mail_mask(addr: str) -> str:
    user, _, dom = (addr or "").partition("@")
    return f"{user[:2]}***@{dom}" if dom else ""


def mail_snippet(s: str) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    for pat, rep in MAIL_SENSITIVE:
        s = pat.sub(rep, s)
    return s[:200]


def mail_store(cfg: dict) -> Path | None:
    m = cfg.get("mail") or {}
    if m.get("store"):
        return Path(m["store"]).expanduser()
    try:
        vers = sorted((p for p in (Path.home() / "Library" / "Mail").iterdir() if p.name.startswith("V")),
                      key=lambda p: int(p.name[1:]) if p.name[1:].isdigit() else -1)
    except FileNotFoundError:
        return None
    return vers[-1] / "MailData" / "Envelope Index" if vers else None


def mail_open_ro(p: Path) -> sqlite3.Connection:
    """只读打开（URI mode=ro）：这条连接上任何写入都会抛 sqlite3.OperationalError。"""
    conn = sqlite3.connect(f"file:{urllib.parse.quote(str(p))}?mode=ro", uri=True, timeout=5)
    conn.execute("PRAGMA query_only = ON")
    return conn


def mail_test_env() -> bool:
    return bool(os.environ.get("XLYS_DATA_DIR") or os.environ.get("XLYS_NOW"))


def mail_wake(cfg: dict, store: Path) -> str:
    """后台拉起「邮件」让它同步，最多等 sync_wait 秒；读完不关它。测试环境里一律不执行 open。"""
    m = cfg.get("mail") or {}
    if not m.get("open_app"):
        return ""
    if mail_test_env():
        return "测试环境，没有拉起邮件应用"
    if subprocess.run(["pgrep", "-x", "Mail"], capture_output=True).returncode == 0:
        return "邮件应用本来就开着"
    subprocess.run(["open", "-gj", "-a", "Mail"], capture_output=True, timeout=15)
    files = [store, store.with_name(store.name + "-wal")]

    def mtime():
        return max((f.stat().st_mtime for f in files if f.exists()), default=0)
    start, last, stable = mtime(), None, 0
    deadline = time.monotonic() + float(m.get("sync_wait", 25))
    while time.monotonic() < deadline:
        time.sleep(1)
        cur = mtime()
        stable = stable + 1 if cur == last else 0
        last = cur
        if cur != start and stable >= 4:   # 动过、又静了 4 秒：当作这轮同步完了
            break
    return "后台拉起了邮件应用等它同步"


def mail_read(conn: sqlite3.Connection, days: int) -> dict:
    """按库读出 {accounts, messages}。表结构对不上就抛 RuntimeError。"""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    need = {"messages", "subjects", "addresses", "recipients", "mailboxes"}
    if need - tables:
        raise RuntimeError(f"表结构对不上：缺 {'、'.join(sorted(need - tables))}")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    need_cols = {"sender", "subject", "date_sent", "date_received", "mailbox", "read", "deleted"}
    if need_cols - cols:
        raise RuntimeError(f"表结构对不上：messages 缺 {'、'.join(sorted(need_cols - cols))}")
    has_sum = "summaries" in tables and "summary" in cols
    key_col = "m.message_id" if "message_id" in cols else "m.ROWID"
    boxes = {}
    for rid, url in conn.execute("SELECT ROWID, url FROM mailboxes"):
        u = urllib.parse.urlsplit(url or "")
        boxes[rid] = {"kind": mail_box_kind(url), "acct": u.netloc if u.scheme != "local" else None}
    labels = {}
    if "labels" in tables:
        for mid, bid in conn.execute("SELECT message_id, mailbox_id FROM labels"):
            labels.setdefault(mid, set()).add(bid)
    # 各账号最新一封（任何文件夹都算：只用来判断同步新不新）
    newest = {}
    for bid, t in conn.execute("SELECT mailbox, MAX(date_received) FROM messages GROUP BY mailbox"):
        a = (boxes.get(bid) or {}).get("acct")
        if a and t:
            newest[a] = max(newest.get(a, 0), t)
    cutoff = (xlys.now() - dt.timedelta(days=days)).timestamp()
    sql = (f"SELECT m.ROWID, {key_col}, m.mailbox, m.date_sent, m.date_received, m.read, m.deleted, "
           f"s.subject, {'su.summary' if has_sum else 'NULL'}, a.address, a.comment "
           "FROM messages m LEFT JOIN subjects s ON s.ROWID = m.subject "
           "LEFT JOIN addresses a ON a.ROWID = m.sender "
           + ("LEFT JOIN summaries su ON su.ROWID = m.summary " if has_sum else "")
           + "WHERE MAX(COALESCE(m.date_received, 0), COALESCE(m.date_sent, 0)) >= ?")
    picked = {}
    for rid, key, bid, sent_t, recv_t, read, deleted, subj, summ, addr, name in conn.execute(sql, (cutoff,)):
        acct = (boxes.get(bid) or {}).get("acct")
        if deleted or not acct:
            continue
        kinds = {(boxes.get(b) or {}).get("kind") for b in {bid} | labels.get(rid, set())}
        if "skip" in kinds or not kinds & {"inbox", "sent"}:
            continue
        box = "sent" if "sent" in kinds else "inbox"
        t = (sent_t or recv_t) if box == "sent" else (recv_t or sent_t)
        if not t or t < cutoff:
            continue
        k = (acct, key if key is not None else f"r{rid}")
        old = picked.get(k)
        if old and not (box == "sent" and old["box"] == "inbox"):
            continue   # 同一封在几个文件夹里各有一行：留一份（有“已发送”就算发出去的）
        picked[k] = {"rid": rid, "acct": acct, "box": box, "t": t, "subject": subj or "", "snippet": mail_snippet(summ),
                     "from": {"name": (name or "").strip(), "email": (addr or "").strip()}, "unread": not read}
    rcpt = {}
    rids = [v["rid"] for v in picked.values()]
    for i in range(0, len(rids), 500):
        chunk = rids[i:i + 500]
        q = f"SELECT r.message, a.address FROM recipients r JOIN addresses a ON a.ROWID = r.address WHERE r.message IN ({','.join('?' * len(chunk))}) ORDER BY r.message, r.type, r.position"
        for mid, addr in conn.execute(q, chunk):
            rcpt.setdefault(mid, []).append(addr)
    # 账号名：已发送的发件人里最多的那个地址；没有已发送时，收件箱里一半以上的信都寄给的那个地址
    accts = sorted(set(newest) | {v["acct"] for v in picked.values()},
                   key=lambda a: min((b for b, x in boxes.items() if x["acct"] == a), default=0))
    sent_from = {a: Counter() for a in accts}
    to_cnt = {a: Counter() for a in accts}
    inbox_n = Counter()
    lab_sent = {b for b, x in boxes.items() if x["kind"] == "sent"}
    if lab_sent:
        for rid, bid, addr in conn.execute("SELECT m.ROWID, m.mailbox, a.address FROM messages m JOIN addresses a ON a.ROWID = m.sender"):
            a = (boxes.get(bid) or {}).get("acct")
            if a in sent_from and ({bid} | labels.get(rid, set())) & lab_sent and addr:
                sent_from[a][addr.lower()] += 1
    for v in picked.values():
        if v["box"] == "inbox":
            inbox_n[v["acct"]] += 1
            for x in set(r.lower() for r in rcpt.get(v["rid"], [])):
                to_cnt[v["acct"]][x] += 1
    label = {}
    for i, a in enumerate(accts, 1):
        addr = sent_from[a].most_common(1)[0][0] if sent_from[a] else None
        if not addr and to_cnt[a]:
            x, n = to_cnt[a].most_common(1)[0]
            addr = x if n * 2 >= inbox_n[a] else None
        label[a] = mail_mask(addr) if addr else f"账号{i}"
    msgs = []
    for v in sorted(picked.values(), key=lambda v: v["t"], reverse=True):
        msgs.append({"account": label[v["acct"]], "box": v["box"],
                     "at": dt.datetime.fromtimestamp(v["t"], xlys.TZ).isoformat(timespec="seconds"),
                     "from": v["from"], "to": rcpt.get(v["rid"], []), "subject": v["subject"],
                     "snippet": v["snippet"], "unread": v["unread"]})
    accounts = [{"account": label[a],
                 "newest": dt.datetime.fromtimestamp(newest[a], xlys.TZ).isoformat(timespec="seconds") if a in newest else None,
                 "inbox": sum(1 for v in picked.values() if v["acct"] == a and v["box"] == "inbox"),
                 "sent": sum(1 for v in picked.values() if v["acct"] == a and v["box"] == "sent")} for a in accts]
    return {"accounts": accounts, "messages": msgs, "newest": max(newest.values()) if newest else None}


def collect_mail(cfg: dict, ts: str) -> dict:
    started = xlys.iso()
    m = cfg.get("mail") or {}
    days = int(m.get("days", 7))
    stale_days = float(m.get("stale_days", 3))
    no_index = "没找到邮件应用的索引，请确认「邮件」已添加邮箱并同步"
    try:
        store = mail_store(cfg)
        if store is None:
            return xlys.scanlog_row("mail", started, "fail", note=no_index)
        store.stat()
        wake = mail_wake(cfg, store)
        conn = mail_open_ro(store)
        try:
            got = mail_read(conn, days)
        finally:
            conn.close()
    except FileNotFoundError:
        return xlys.scanlog_row("mail", started, "fail", note=no_index)
    except PermissionError:
        return xlys.scanlog_row("mail", started, "fail",
                                note="macOS 拒绝扫描程序读取邮件索引。请检查该程序的「完全磁盘访问权限」")
    except sqlite3.Error as e:
        return xlys.scanlog_row("mail", started, "fail",
                                note=f"邮件应用的索引打不开：{e}")
    except (RuntimeError, OSError) as e:
        return xlys.scanlog_row("mail", started, "fail", note=f"邮件应用的索引读不了：{e}")
    now = xlys.now()
    newest = dt.datetime.fromtimestamp(got["newest"], xlys.TZ) if got["newest"] else None
    stale = newest is None or (now - newest).total_seconds() > stale_days * 86400
    snap = {"generated": xlys.iso(), "days": days, "stale": stale, "accounts": got["accounts"], "messages": got["messages"]}
    xlys.write_json(xlys.path("raw", "mail", "latest.json"), snap)
    n_in = sum(a["inbox"] for a in got["accounts"])
    n_out = sum(a["sent"] for a in got["accounts"])

    def md(s):
        t = xlys.parse_time(s)
        return f"{t.month}/{t.day}" if t else "没有"
    per = "；".join(f"{a['account']} 最新一封 {md(a['newest'])}" for a in got["accounts"]) or "库里没有邮件"
    note = per + "；只读本机索引，只有主题和摘要"
    if wake:
        note += f"；{wake}"
    if stale:
        lead = f"邮件应用最新一封是 {newest.month}/{newest.day}" if newest else "邮件应用里还没有任何邮件"
        note = f"{lead}，可能没在同步；这轮的‘没查到’不算数；" + note
    return xlys.scanlog_row("mail", started, "warn" if stale else "ok",
                            range_=f"{len(got['accounts'])} 个邮箱 · 收件箱 + 已发送 · 最近 {days} 天",
                            read=f"收 {n_in} 封、发 {n_out} 封", found=0, note=note)


# ---------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="chaoxi,minutes,files,assistant,mail,chats,company,xxt")
    a = ap.parse_args(argv)
    only = set(a.only.split(","))
    cfg = xlys.load_config()
    ts = xlys.stamp()
    rows, cands, links = [], [], {}
    if "chaoxi" in only:
        if cfg["sources"].get("chaoxi"):
            c, links, r = collect_chaoxi(cfg, ts)
            cands += c
        else:
            r = xlys.scanlog_row("chaoxi", xlys.iso(), "off", note="没装朝夕，或者 config 里关闭了")
        rows.append(r)
    if "minutes" in only:
        if cfg["sources"].get("minutes"):
            c, r = collect_minutes(cfg, ts)
            cands += c
        else:
            r = xlys.scanlog_row("minutes", xlys.iso(), "off", note="config 里关闭了")
        rows.append(r)
    if "files" in only:
        if cfg["sources"].get("files"):
            c, r = collect_files(cfg, ts)
            cands += c
        else:
            r = xlys.scanlog_row("files", xlys.iso(), "off", note="config 里关闭了")
        rows.append(r)
    if "assistant" in only and cfg["sources"].get("assistant"):   # 没开就不记行，页面按“未接入”显示
        c, r = collect_assistant(cfg, ts)
        cands += c
        rows.append(r)
    if "company" in only and cfg["sources"].get("company"):
        import company
        rows.append(company.collect(cfg))
    if "chats" in only and cfg["sources"].get("chats"):
        import dialogues
        rows.append(dialogues.collect(cfg))
    if "mail" in only and cfg["sources"].get("mail"):   # 没开就不记行，和以前一样
        rows.append(collect_mail(cfg, ts))
    if "xxt" in only and cfg["sources"].get("xxt"):
        import chaoxing
        rows.append(chaoxing.collect(cfg))
    elif "xxt" in only:
        rows.append(xlys.scanlog_row("xxt", xlys.iso(), "off", note="未启用学习通"))
    out = xlys.path("candidates", f"{ts}-collect.json")
    xlys.write_json(out, {"generated": xlys.iso(), "by": "collect", "items": cands, "links": links,
                          "sources": sorted(only)})
    for r in rows:
        xlys.append_jsonl(xlys.path("scanlog.jsonl"), r)
    xlys.prune_raw(14)
    for r in rows:
        print(f"{r['source']:8s} {r['state']:4s} found={r.get('found', 0)} {r.get('read', '')} {r.get('note', '')[:80]}")
    if "minutes" in only and cfg["sources"].get("minutes"):
        from notes_check import RECORDING_RULE
        print(RECORDING_RULE)
    print("candidates →", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
