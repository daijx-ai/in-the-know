#!/usr/bin/env python3
"""检查已配置微信群的读取进度。游标落后 30 小时、缺记录或来源不完整时返回 1。"""
from __future__ import annotations

import datetime as dt
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

LIMIT_H = {"自己读": 30, "自己读 + 后台补记": 30, "只要变更与点名": 30}


def _groups(led: dict, cfg: dict, now: dt.datetime) -> list:
    cur = led.get("wechat_cursor") or {}
    if not isinstance(cur, dict):
        cur = {}
    wx = cfg.get("wechat")
    tiers = wx.get("tiers") if isinstance(wx, dict) else {}
    groups = {}
    for tier, limit in LIMIT_H.items():
        names = tiers.get(tier) if isinstance(tiers, dict) else None
        for group in names if isinstance(names, list) else []:
            if isinstance(group, str) and group.strip():
                groups.setdefault(group, (tier, limit))

    # 先保留所有全名匹配。简写必须双向唯一，不因配置顺序不同而换群。
    candidates = {g: [k for k in cur if isinstance(k, str) and k.strip() and (g in k or k in g)]
                  for g in groups if g not in cur}
    uses = Counter(k for keys in candidates.values() for k in keys)
    matched = []
    for group, (tier, limit) in groups.items():
        keys = candidates.get(group, [])
        raw = cur.get(group)
        if len(keys) == 1 and uses[keys[0]] == 1 and keys[0] not in groups:
            raw = cur[keys[0]]
        t = xlys.recorded_time(raw, now)
        matched.append({"group": group, "tier": tier, "limit": limit, "at": t,
                        "hours": (now - t).total_seconds() / 3600 if t else None})
    return matched


def _gap(last: dict, finished: dt.datetime | None) -> str:
    """只输出固定说明，不把群名、路径或原始错误带进简报和手机快照。"""
    if not last:
        return "没有微信扫描记录，无法核实这次读取情况。"
    state = last.get("state")
    if state == "off":
        return "最近一次扫描未读取微信。"
    raw = last.get("coverage")
    meta = raw if isinstance(raw, dict) else {}
    status = meta.get("status") if isinstance(raw, dict) else raw
    reason = " ".join(str(last.get(k) or "") for k in ("note", "error", "message")).lower()
    failed = state == "fail"
    prefix = "最近一次微信读取失败，" if failed else ""
    if (status == "partial_missing_key" or last.get("missing_key_shards") or meta.get("missing_key_shards")
            or re.search(r"missing key|key missing|密钥缺失|缺少密钥|缺密钥|missing_key_shards\s*[:=]\s*(?:\[\s*[^\]\s]|[1-9])", reason)):
        return prefix + "部分微信消息分片的密钥缺失，仍可能漏消息。"
    if re.search(r"permissionerror|permission denied|not permitted|权限不足|没有权限", reason):
        return prefix + "扫描程序的系统权限不足，需先恢复它的读取权限再补读。"
    if (last.get("missing_shards") or meta.get("missing_shards")
            or re.search(r"分片.{0,12}(缺失|失败|不全|未读|读不到)|缺少.{0,8}分片|missing shards?", reason)):
        return prefix + "微信消息分片读取不完整。"
    if failed:
        return prefix + "需先解决读取问题再补读。"
    if not finished:
        return "最近一次微信扫描时间缺失或无效。"
    if last.get("freshness_warning") or meta.get("freshness_warning"):
        return "微信消息的时效无法确认。"
    if (state != "ok" or (isinstance(status, str) and status.startswith("partial_")) or raw in ("partial", "incomplete", False) or meta.get("complete") is False
            or meta.get("status") in ("partial", "incomplete") or meta.get("partial")
            or any(r.get(k) for r in (last, meta) for k in ("truncated", "has_more"))):
        return "最近一次微信读取不完整。"
    return ""


def visible_read(row, finished):
    """最新消息不是完整覆盖进度。只显示同批有记录、没有缺页的可读部分。"""
    meta = row.get("coverage")
    if (finished and isinstance(meta, dict) and meta.get("pages_complete") is True
            and row.get("state") in ("ok", "warn") and not row.get("halted")
            and not any(obj.get(k) for obj in (row, meta)
                        for k in ("has_more", "truncated", "freshness_warning"))):
        return xlys.recorded_time(meta.get("visible_at"), finished)


def _failure_note(led, rows, now):
    # 同日重试只算一天，停用回执不算扫描。只统计到今天为止连续且全失败的自然日。
    days = {}
    halted = (led.get("halted") or {}).get("wechat") or {}
    at = xlys.recorded_time(halted.get("at"), now)
    for row in rows:
        t = xlys.recorded_time(row.get("finished"), now)
        if not t:
            continue
        if row.get("halted"):
            at = at or t
        else:
            days.setdefault(t.date(), set()).add(row.get("state"))
    n = 0
    while days.get(now.date() - dt.timedelta(days=n)) == {"fail"}:
        n += 1
    note = f"微信连续 {n} 天读取失败。" if n >= 2 else ""
    if at:
        # 后续部分读取也不能证明排程已恢复，只报告本次实际进展。
        last=next((r for r in reversed(rows) if not r.get("halted")), {})
        finished=xlys.recorded_time(last.get("finished"),now)
        if finished and finished>at and last.get("state") in ("warn","ok"):
            return note+f"{finished.month}/{finished.day} {finished:%H:%M} 有新的读取记录，覆盖范围仍不完整。"
        outcome = {True: "曾停用每日主扫描", False: "尝试停用每日主扫描失败"}.get(
            halted.get("automation_disabled"), "有主扫描停用记录")
        note += f"{at.month}/{at.day} {outcome}，请核对主扫描是否开启。"
    return note


def coverage(led: dict, cfg: dict, now: dt.datetime, rows: list) -> dict:
    """群游标与来源结果分开核实。旧记录没有分片字段时只描述群进度。"""
    now = now.astimezone(xlys.TZ)
    matched = _groups(led, cfg, now)
    times = [m["at"] for m in matched if m["at"]]
    complete = bool(matched) and len(times) == len(matched)
    oldest = min(times) if times else None
    rows = [r for r in rows if isinstance(r, dict) and r.get("source") == "wechat"]
    last = next((r for r in reversed(rows) if not r.get("halted")), {})
    finished = xlys.recorded_time(last.get("finished"), now)
    gap = _gap(last, finished)
    warn, fail = xlys.FRESHNESS["wechat"]
    earliest = min(t for t in (oldest, finished, now) if t)
    age = (now - earliest).total_seconds() / 3600
    if gap:
        gap += _failure_note(led, rows, now)
    current = complete and not gap and earliest.date() == now.date() and age <= warn
    failed = not last or last.get("state") == "fail" or age > fail

    def stamp(t):
        return (f"{t.year}/" if t.year != now.year else "") + f"{t.month}/{t.day} {t:%H:%M}"

    if complete:
        note = f"已配置的 {len(matched)} 个微信群，最早的已确认读取进度是 {stamp(oldest)}。"
    elif matched:
        note = f"已配置的 {len(matched)} 个微信群中，{len(matched) - len(times)} 个缺少可核实的读取进度，不能判断是否读过。"
        if oldest:
            note += f"其余群最早读到 {stamp(oldest)}，不能代表全部微信群。"
    else:
        note = "微信应读范围未配置，无法确认整体覆盖。"
        cur = led.get("wechat_cursor")
        known = [t for v in cur.values() if (t := xlys.recorded_time(v, now))] if isinstance(cur, dict) else []
        if known:
            note += f"最近一处读取进度是 {stamp(max(known))}，不能代表全部微信群。"
        else:
            note += "没有可核实的读取进度，不能判断是否读过。"
    visible = visible_read(last, finished)
    if visible and gap:
        meta = last["coverage"]
        read, total = meta.get("readable_shards"), meta.get("total_shards")
        if type(read) is int and type(total) is int and 0 < read < total:
            note = f"微信只能读到 {total} 个消息分片中的 {read} 个，最新可见消息是 {stamp(visible)}。" + note
        else:
            note = f"本轮仅核到可读部分，最新消息是 {stamp(visible)}。" + note
    if finished and not gap and (finished.date() != now.date() or now - finished > dt.timedelta(hours=warn)):
        note += f"上次微信扫描结束于 {stamp(finished)}。"
    return {"current": current, "complete": complete, "oldest": oldest, "groups": matched,
            "failed": failed, "note": note + gap, "gap": gap, "stale": age > warn}


def _behind(groups: list) -> list:
    return [{"group": m["group"], "tier": m["tier"], "hours": m["hours"]}
            for m in groups if m["hours"] is None or m["hours"] > m["limit"]]


def behind() -> list:
    return _behind(_groups(xlys.read_json(xlys.path("ledger.json")) or {}, xlys.load_config(), xlys.now()))


def main() -> int:
    cfg = xlys.load_config()
    if not cfg["sources"].get("wechat"):
        print("微信未启用。")
        return 0
    status = coverage(xlys.read_json(xlys.path("ledger.json")) or {}, cfg, xlys.now(),
                      xlys.read_jsonl(xlys.path("scanlog.jsonl")))
    rows = _behind(status["groups"])
    for r in rows:
        age = "缺少可核实的游标，不能判断是否读过" if r["hours"] is None else f"{r['hours']:.0f} 小时未更新读取进度"
        print(f"[{r['tier']}] {r['group']}：{age}。请核对群名和读取记录。")
    print(status["note"])
    return int(bool(rows or status["gap"] or status["failed"] or not status["complete"]))


if __name__ == "__main__":
    sys.exit(main())
