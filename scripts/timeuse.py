#!/usr/bin/env python3
"""心里有数 · 时间去哪了：这台 Mac 每天在前台的时间，按事情归类。

来源（都只读）：
  系统的应用使用记录  ~/Library/Application Support/Knowledge/knowledgeC.db 的 /app/usage：哪个应用在前台、多久（准）
                      这个文件要“完全磁盘访问权限”才读得到。菜单栏应用拉起的服务没有这个权限，
                      所以存档由每小时的前置检查（scan_needed.py，在 Orca 里跑）顺手做，服务只读存档。
  Codex 电脑使用记录  ~/.codex/memories/extensions/skysight/resources 里每 10 分钟一份摘要：那段时间在做什么
两个来源都会自己过期，所以每次调用都把读到的并进 $DATA/timeuse/days/<日期>.json，只增不减。
归类规则是个人数据，放 $DATA/timeuse/rules.json，不进仓库；没有这个文件时只按应用名分。

一天从凌晨 4 点算起。一格 10 分钟里同时做几件事的，按摘要里各件事的篇幅分摊，所以每件事的时长是估算。

用法：python3 scripts/timeuse.py archive   存档
      python3 scripts/timeuse.py show      打印最近几天
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import plistlib
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

DAY_STARTS = 4            # 一天从几点算起
SLOT = 600                # 一格的秒数
MAC_EPOCH = 978307200     # knowledgeC 的时间从 2001-01-01 起算
SCATTER = "零散"
UNKNOWN = "没留下内容"
OTHER = "其他小事"
MAIN_N = 8                # 单独上色的类别数，其余并成“其他小事”
PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#7a5fd0", "#3aa8c1", "#8a6d4f"]
WEEKDAYS = "一二三四五六日"


def _dir() -> Path:
    return xlys.data_dir() / "timeuse"


def _knowledge_db() -> Path:
    return Path(os.environ.get("XLYS_KNOWLEDGE_DB") or Path.home() / "Library/Application Support/Knowledge/knowledgeC.db")


def _summary_dir() -> Path:
    return Path(os.environ.get("XLYS_SKYSIGHT_DIR") or Path.home() / ".codex/memories/extensions/skysight/resources")


def logical_day(t: _dt.datetime) -> str:
    return (t - _dt.timedelta(hours=DAY_STARTS)).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- 读两个来源
def read_usage() -> dict[str, dict[str, dict[str, float]]]:
    """{日期: {"HH:MM": {应用标识: 秒}}}。读不到时抛异常，由调用方说明。"""
    con = sqlite3.connect(_knowledge_db().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        rows = con.execute("select ZVALUESTRING, ZSTARTDATE, ZENDDATE from ZOBJECT "
                           "where ZSTREAMNAME = '/app/usage' order by ZSTARTDATE").fetchall()
    finally:
        con.close()
    out: dict[str, dict[str, dict[str, float]]] = {}
    for app, s, e in rows:
        if s is None or e is None or e <= s or e - s > 6 * 3600:   # 超过 6 小时的一条多半是睡眠没收尾
            continue
        t, end = s + MAC_EPOCH, e + MAC_EPOCH
        while t < end:
            b = int(t) // SLOT * SLOT
            nxt = min(end, b + SLOT)
            at = _dt.datetime.fromtimestamp(b, xlys.TZ)
            apps = out.setdefault(logical_day(at), {}).setdefault(at.strftime("%H:%M"), {})
            apps[app or "?"] = apps.get(app or "?", 0) + (nxt - t)
            t = nxt
    return out


_NAME = re.compile(r"(\d{4}-\d\d-\d\d)T(\d\d)-(\d\d)-\d\d-.*-10min-memory-summary\.md$")


def read_summaries() -> dict[str, dict[str, dict]]:
    """{日期: {"HH:MM": {title, heads, lens}}}。文件名里是 UTC。"""
    out: dict[str, dict[str, dict]] = {}
    d = _summary_dir()
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*-10min-memory-summary.md")):
        m = _NAME.search(p.name)
        if not m:
            continue
        at = _dt.datetime.strptime(m.group(1) + m.group(2) + m.group(3), "%Y-%m-%d%H%M").replace(
            tzinfo=_dt.timezone.utc).astimezone(xlys.TZ)
        try:
            s = p.read_text(encoding="utf-8")
        except OSError:
            continue
        title = re.search(r"^title:\s*(.*)$", s, re.M)
        rec = s.split("## Recording summary", 1)[1] if "## Recording summary" in s else ""
        rec = rec.split("\n## ", 1)[0]
        heads = re.findall(r"^###\s+(.*)$", rec, re.M)
        lens = [len(x.strip()) for x in re.split(r"^###\s+.*$", rec, flags=re.M)[1:]]
        out.setdefault(logical_day(at), {})[at.strftime("%H:%M")] = {
            "title": title.group(1).strip() if title else "", "heads": heads, "lens": lens}
    return out


# ---------------------------------------------------------------- 存档：只增不减
def _day_file(day: str) -> Path:
    return _dir() / "days" / f"{day}.json"


def load_day(day: str) -> dict:
    return xlys.read_json(_day_file(day), {"date": day, "slots": {}})


def archive() -> dict:
    """把两个来源现在还读得到的并进每天的存档。返回各来源的状态。"""
    status = {"usage": {"ok": True, "error": ""}, "summaries": {"ok": True, "error": ""}}
    try:
        usage = read_usage()
    except (sqlite3.Error, OSError) as e:
        usage, status["usage"] = {}, {"ok": False, "error": str(e)}
    summaries = read_summaries()
    if not _summary_dir().is_dir():
        status["summaries"] = {"ok": False, "error": "没有找到 Codex 的电脑使用记录"}
    for day in sorted(set(usage) | set(summaries)):
        rec = load_day(day)
        before = json.dumps(rec["slots"], sort_keys=True, ensure_ascii=False)
        for k, apps in usage.get(day, {}).items():
            slot = rec["slots"].setdefault(k, {})
            old = slot.get("apps") or {}
            # 同一格再读到时取较大的那份：系统记录会补全，不会变少
            if sum(apps.values()) >= sum(old.values()):
                slot["apps"] = {a: round(v, 1) for a, v in apps.items()}
        for k, summ in summaries.get(day, {}).items():
            rec["slots"].setdefault(k, {}).update(summ)
        if json.dumps(rec["slots"], sort_keys=True, ensure_ascii=False) != before:
            rec["saved_at"] = xlys.iso()
            xlys.write_json(_day_file(day), rec)
    # 记下每个来源上次读成功的时间：本机服务没有读系统记录的权限时，页面据此说明“记到几点”
    prev = xlys.read_json(_dir() / "status.json", {}) or {}
    for name, st in status.items():
        st["last_ok"] = xlys.iso() if st["ok"] else (prev.get(name) or {}).get("last_ok", "")
    xlys.write_json(_dir() / "status.json", {**status, "at": xlys.iso()})
    return status


# ---------------------------------------------------------------- 归类
def load_rules() -> dict:
    r = xlys.read_json(_dir() / "rules.json", {})
    return {"rules": [(c, re.compile(p)) for c, p in r.get("rules", [])],
            "app_categories": r.get("app_categories", {}),
            "app_names": r.get("app_names", {}),
            "colors": r.get("colors", {})}


def category(text: str, rules: dict) -> str:
    for c, pat in rules["rules"]:
        if pat.search(text):
            return c
    return SCATTER


def split_slot(slot: dict, rules: dict) -> dict[str, float]:
    """一格里的前台秒数分到各件事上。合计等于这一格的前台秒数。"""
    apps = slot.get("apps") or {}
    sec = sum(apps.values())
    if sec <= 0:
        return {}
    by_app = rules["app_categories"]
    heads = slot.get("heads") or ([slot["title"]] if slot.get("title") else [])
    if not heads:
        out: dict[str, float] = {}
        for a, s in apps.items():
            c = by_app.get(a, UNKNOWN)
            out[c] = out.get(c, 0) + s
        return out
    lens = slot.get("lens") or []
    weights = [max(lens[i] if i < len(lens) else 0, 30) for i in range(len(heads))]
    total = sum(weights)
    out = {}
    for h, w in zip(heads, weights):
        c = category(h, rules)
        out[c] = out.get(c, 0) + sec * w / total
    if len(out) > 1 and SCATTER in out:      # 零散切换并进这一格的主项
        z = out.pop(SCATTER)
        top = max(out, key=out.get)
        out[top] += z
    # 由应用决定的类别（比如沟通），不超过那些应用实际在前台的秒数；多出来的还给其他事
    for c in set(by_app.values()):
        cap = sum(s for a, s in apps.items() if by_app.get(a) == c)
        if len(out) > 1 and out.get(c, 0) > cap:
            extra = out[c] - cap
            rest = sum(v for k, v in out.items() if k != c)
            for k in out:
                if k != c:
                    out[k] += extra * out[k] / rest
            out[c] = cap
            if out[c] < 1:
                del out[c]
    return out


_APP_NAME_CACHE: dict[str, str] = {}


def app_name(bundle: str, rules: dict) -> str:
    if bundle in rules["app_names"]:
        return rules["app_names"][bundle]
    if not _APP_NAME_CACHE:
        _APP_NAME_CACHE["?"] = "?"
        for base in ("/Applications", "/System/Applications", str(Path.home() / "Applications")):
            for p in Path(base).glob("*.app"):
                try:
                    with open(p / "Contents/Info.plist", "rb") as f:
                        info = plistlib.load(f)
                except (OSError, plistlib.InvalidFileException, ValueError):
                    continue
                if info.get("CFBundleIdentifier"):
                    _APP_NAME_CACHE.setdefault(info["CFBundleIdentifier"], p.stem)
    return _APP_NAME_CACHE.get(bundle, bundle.split(".")[-1])


def _order(k: str) -> int:
    hh, mm = int(k[:2]), int(k[3:])
    return (hh + (24 if hh < DAY_STARTS else 0)) * 6 + mm // 10


def _smooth(slots: list[dict]) -> list[str]:
    """只影响明细里一格显示成哪件事：夹在同一件事中间、自己也沾边的格子跟着两边走。不改时长。"""
    shown = [s["top"] for s in slots]

    def share(s: dict, c: str) -> float:
        return s["parts"].get(c, 0) / (sum(s["parts"].values()) or 1)

    for _ in range(2):
        for i, s in enumerate(slots):
            prev = shown[i - 1] if i and s["o"] - slots[i - 1]["o"] <= 2 else None
            nxt = shown[i + 1] if i + 1 < len(slots) and slots[i + 1]["o"] - s["o"] <= 2 else None
            cand = [c for c in (prev, nxt) if c and c != shown[i]]
            if not cand or (shown[i] in (prev, nxt) and share(s, shown[i]) >= 0.6):
                continue
            if prev == nxt and share(s, prev) >= 0.2:
                shown[i] = prev
            elif shown[i] not in (prev, nxt):
                best = max(cand, key=lambda c: share(s, c))
                if share(s, best) >= 0.3:
                    shown[i] = best
    return shown


def build_day(rec: dict, rules: dict) -> dict | None:
    cats: dict[str, float] = {}
    apps: dict[str, float] = {}
    slots = []
    for k in sorted(rec["slots"], key=_order):
        slot = rec["slots"][k]
        parts = split_slot(slot, rules)
        sec = sum(parts.values())
        if sec < 20:
            continue
        for c, v in parts.items():
            cats[c] = cats.get(c, 0) + v
        for a, v in (slot.get("apps") or {}).items():
            n = app_name(a, rules)
            apps[n] = apps.get(n, 0) + v
        slots.append({"k": k, "o": _order(k), "m": round(sec / 60, 1), "parts": parts,
                      "top": max(parts, key=parts.get), "title": slot.get("title", "")})
    if not slots:
        return None
    shown = _smooth(slots)
    y, m, d = map(int, rec["date"].split("-"))
    return {"d": rec["date"], "label": f"{m}月{d}日 周{WEEKDAYS[_dt.date(y, m, d).weekday()]}",
            "cats": {c: round(v / 60, 1) for c, v in cats.items()},
            "slots": [[s["k"], s["m"], c, s["title"]] for s, c in zip(slots, shown)],
            "apps": [[n, round(v / 60)] for n, v in sorted(apps.items(), key=lambda x: -x[1])[:6] if v >= 300]}


_last_archive = 0.0


def view(max_days: int = 60) -> dict:
    """页面用的数据。先存档（5 分钟内不重复读来源），再从存档里出。"""
    global _last_archive
    if time.time() - _last_archive > 300:
        status = archive()
        _last_archive = time.time()
    else:
        status = xlys.read_json(_dir() / "status.json", {})
    rules = load_rules()
    files = sorted((_dir() / "days").glob("*.json"))[-max_days:]
    days = [d for d in (build_day(xlys.read_json(p, {"date": p.stem, "slots": {}}), rules) for p in files) if d]
    totals: dict[str, float] = {}
    for d in days[-30:]:
        for c, v in d["cats"].items():
            totals[c] = totals.get(c, 0) + v
    ranked = [c for c in sorted(totals, key=lambda c: -totals[c]) if c not in (SCATTER, UNKNOWN)]
    order = [c for c, _ in rules["rules"]]
    known = list(dict.fromkeys(order + ranked))
    colors = {c: rules["colors"].get(c) or PALETTE[i % len(PALETTE)] for i, c in enumerate(c for c in known if c != SCATTER)}
    today = logical_day(xlys.now())
    return {"ok": True, "days": days, "today": today, "main": ranked[:MAIN_N], "colors": colors,
            "other": OTHER, "unknown": UNKNOWN, "scatter": SCATTER, "has_rules": bool(rules["rules"]),
            "sources": status, "day_starts": DAY_STARTS, "now": xlys.iso()}


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "show"
    if cmd == "archive":
        st = archive()
        for name, label in (("usage", "系统的应用使用记录"), ("summaries", "Codex 电脑使用记录")):
            print(f"{label}：{'读到了' if st[name]['ok'] else '没读到：' + st[name]['error']}")
        print(f"存档在 {_dir() / 'days'}，共 {len(list((_dir() / 'days').glob('*.json')))} 天")
        return 0 if st["usage"]["ok"] else 1
    v = view()
    for d in v["days"][-10:]:
        total = sum(d["cats"].values())
        top = "，".join(f"{c} {m / 60:.1f}" for c, m in sorted(d["cats"].items(), key=lambda x: -x[1])[:5])
        print(f"{d['label']}  {total / 60:.1f} 小时  {top}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
