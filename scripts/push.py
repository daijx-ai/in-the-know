#!/usr/bin/env python3
"""心里有数 · 早上推到飞书的那一条：只列“要你动手”和“等你一句话”里最该先处理的 3 件。

可由任意定时任务或消息机器人调用：标准输出就是要发的内容；什么都没有就不输出，那就不发。
只读：不改总账、不写 brief-latest.json。回复由 scripts/reply.py 处理。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["XLYS_BRIEF_NO_WRITE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import brief  # noqa: E402
import xlys  # noqa: E402

TOP = 3


def pick(b: dict) -> list:
    """前 3 件要他的（you/say），再加最多 2 件可以交给 AI 的，编号连着排，回复时都能对号。"""
    pool = [x for g in b["groups"] if g["key"] in ("you", "say") for x in g["items"]]
    nxt = b.get("next")
    pool.sort(key=lambda x: (x is not nxt and x["id"] != (nxt or {}).get("id"), x["overdue"], x["due"] or "9999"))
    ai = [x for g in b["groups"] if g["key"] == "ai" for x in g["items"] if (x.get("dispatch") or {}).get("status") in (None, "idle", "failed")]
    return pool[:TOP] + ai[:2]


def _short(s: str, limit: int = 120) -> str:
    """不在半截字上硬切：超长就切到最后一个句号或分号（半截字像“（分…”“的 W…”会看不懂）。"""
    s = s.strip()
    if len(s) <= limit:
        return s
    cut = max(s.rfind(c, 0, limit) for c in "。；;")
    return s[:cut + 1] if cut > 20 else s[:limit].rstrip("，、 ") + "…"


def source_gaps() -> list:
    """最近一次扫描里读不到的来源（微信、邮箱），尤其是系统权限掉了这种不会自己好的。"""
    rows = xlys.read_jsonl(xlys.path("scanlog.jsonl"))
    perm, other = [], []
    for sid, name in (("wechat", "微信"), ("mail", "邮箱")):
        last = next((r for r in reversed(rows) if r.get("source") == sid), None)
        if not last or last.get("state") != "fail":
            continue
        note = last.get("note") or ""
        if "Permission" in note or "not permitted" in note or "没找到邮件应用" in note:
            perm.append(name)
        else:
            other.append(f"{name}这次没读成")
    try:
        import coverage_check  # noqa: PLC0415
        n = len(coverage_check.behind())
        if n and "微信" not in perm:   # 权限掉了时上面已经说过微信读不到
            other.append(f"微信有 {n} 个群超过一天没读到，今天的清单可能不全")
    except Exception:  # noqa: BLE001
        pass
    if perm:
        other.insert(0, "和".join(perm) + "没读到（可能漏了新消息）：回电脑打开「系统设置 › 隐私与安全性 › 完全磁盘访问权限」，把 Orca 的开关关掉再打开，然后重开 Orca")
    return other


def render(b: dict) -> str:
    rows = pick(b)
    if not rows:
        return ""
    say = {y["id"] for g in b["groups"] if g["key"] == "say" for y in g["items"]}
    ai = {y["id"] for g in b["groups"] if g["key"] == "ai" for y in g["items"]}
    mine = [x for x in rows if x["id"] not in ai]
    total = b["counts"]["you"] + b["counts"]["say"]
    lines = []
    if b.get("stale_scan"):
        lines.append("今早的扫描还没跑成，下面是上一次的结果。")
    lines.append(f"心里有数 · 今天 {total} 件要你" + (f"，先看最急的 {len(mine)} 件：" if total > len(mine) else "："))
    for i, x in enumerate(rows, 1):
        if x["id"] in ai and (i == 1 or rows[i - 2]["id"] not in ai):
            lines.append("可以直接交给 AI 的：")
        when = x.get("when") or ""
        when = f"已过 {when}" if x.get("overdue") and when else when
        step = _short((x.get("you") or "").replace("点完成", f"回“{i} 完成”"))
        lines.append(f"{i}. {x['title']}" + (f"（{when}）" if when else "") + (f"\n   → {step}" if step else ""))
    hint = "直接回复，比如“1 完成”“2 不用做”“3 周末”（改期会排进朝夕，也可回“3 12.2”），可以一次回几条"
    if any(x["id"] in say for x in rows):
        hint += "；拍板的回“按默认”"
    if any(x["id"] in ai for x in rows):
        hint += "；“4 交给 AI”就派出去（电脑开着才会跑）"
    lines.append(hint + "。")
    gaps = source_gaps()
    if gaps:
        lines.append("⚠ " + "；".join(gaps) + "。")
    return "\n".join(lines)


def remember(b: dict) -> None:
    """记下这次推送里 1/2/3 各是哪件，回复时（scripts/reply.py）按它对号。"""
    say = {y["id"] for g in b["groups"] if g["key"] == "say" for y in g["items"]}
    ai = {y["id"] for g in b["groups"] if g["key"] == "ai" for y in g["items"]}
    rows = [{"n": i, "id": x["id"], "title": x["title"], "say": x["id"] in say, "ai": x["id"] in ai} for i, x in enumerate(pick(b), 1)]
    xlys.write_json(xlys.path("push-latest.json"), {"at": xlys.iso(), "items": rows})


if __name__ == "__main__":
    b = brief.build()
    out = render(b)
    if out:
        if "--preview" not in sys.argv:
            remember(b)
        print(out)
