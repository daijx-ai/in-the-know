#!/usr/bin/env python3
"""把总账里和事项卡对得上的变化，追加到那张事项卡的 动态.md。

为什么有它：事项卡的动态原来指望各个会话自觉来记，结果没人记。总账每天都会清点一遍，
所以由它顺手把“新进了什么、截止改了、哪条了结了”各记一行。只追加、不改写，同一个变化只记一次。

什么算“对得上”：
  1. 这条本来就是这张卡的“下一步”（来源是 助理目录 · 事项卡·<领域>/<事项>·…）；
  2. 别的来源的事，标题或原话里出现了 config.json 里 assistant.card_keywords 给这张卡配的关键词。
  同一层同时指向多张卡时不代选，归属待确认的记录先不写。动态文件缺失时不新建，恢复后下次清点再试。

开关：config.json 里 assistant.writeback=true 且填了 assistant.cards_root 才做。merge.py 合并完会调用；
也可以单独跑：python3 scripts/writeback.py [--dry-run]
记过哪些变化存在本机数据目录的 writeback.json。第一次运行只补最近 24 小时的，不翻旧账。
"""
from __future__ import annotations

from contextlib import nullcontext
import datetime as dt
import hashlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

CARD_PREFIX = "事项卡·"


def card_of(it: dict, keywords: dict) -> tuple[str | None, bool]:
    """返回（<领域>/<事项>，是不是这张卡自己的下一步）。"""
    cards = set()
    for r in it.get("refs") or [it]:
        ref = str(r.get("source_ref") or "")
        if r.get("source") == "assistant" and ref.startswith(CARD_PREFIX):
            cards.add(ref[len(CARD_PREFIX):].rsplit("·", 1)[0])
    own = bool(cards)
    if not own:
        title, quote = it.get("title") or "", it.get("quote") or ""
        cards = {card for card, kws in (keywords or {}).items()
                 if any(k and (k in title or k in quote) for k in kws)}
    if len(cards) != 1:
        return None, False
    card = cards.pop()
    parts = card.split("/")
    if len(parts) != 2 or any(not p or p.startswith(".") for p in parts):
        return None, False
    return card, own


def md(d: str | None) -> str:
    return d[5:].replace("-", "/") if d else "没有日期"


def src_name(it: dict) -> str:
    return xlys.SOURCE_NAMES.get(it.get("source"), it.get("source") or "未知来源")


def events_for(it: dict, own: bool, done: bool, since: str, legacy_until: str = "") -> list:
    """一条总账记录现在能记的变化：[(去重键, 一句话)]。"""
    iid, title = it["id"], it.get("title") or "（没有标题）"
    out = []
    if not own and (it.get("first_seen") or "") >= since:
        due = f"，截止 {md(it['due'])}" if it.get("due") else ""
        out.append((f"{iid}:new", f"新进一条“{title}”{due}（来源：{src_name(it)}）"))
    visits, last = {}, {}
    for h in it.get("history") or []:
        if (h.get("at") or "") < since:
            continue
        field, value = h.get("field"), h.get("new")
        if field not in ("due", "change") or (field == "change" and not value):
            continue
        if field in last and last[field] == value:
            continue
        last[field] = value
        # 旧键只认新值。改回同一天也要记，但不为升级重放旧历史。
        key = f"{iid}:{field}:{value}"
        visits[key] = visits.get(key, 0) + 1
        if visits[key] > 1 and (h.get("at") or "") > legacy_until:
            key += f":#{visits[key]}"
        detail = f"的截止从 {md(h.get('old'))} 改到 {md(value)}" if field == "due" else f"有变更：{value}"
        out.append((key, f"“{title}”{detail}（{h.get('src') or src_name(it)}）"))
    if done:
        out.append((f"{iid}:done", f"“{title}”已了结"))
    return out


def run(dry: bool = False) -> list:
    cfg = xlys.load_config()
    a = cfg.get("assistant") or {}
    if not a.get("writeback") or not a.get("cards_root"):
        return []
    import app  # noqa: PLC0415  延迟导入：只在真要写回时才需要 state
    # 每日扫描和手动刷新都可能调用 merge，在同一把锁里核对回执、追加并保存。
    with nullcontext() if dry else app.LOCK:
        return _writeback(a, app, dry)


def _writeback(a: dict, app, dry: bool) -> list:
    root = Path(a["cards_root"]).resolve()
    led = xlys.read_json(xlys.path("ledger.json")) or {}
    st = app.load_state()
    receipt = xlys.path("writeback.json")
    first = not receipt.exists()
    mem = {} if first else xlys.read_json(receipt)
    if not first and (not isinstance(mem, dict) or not isinstance(mem.get("seen"), list)):
        raise ValueError("写回回执无法读取，已暂停追加。请先恢复本机 writeback.json。")
    legacy_until = mem.get("legacy_until", mem.get("updated")) or ""
    seen = set(mem.get("seen") or [])
    since = mem.get("since") or xlys.iso(xlys.now() - dt.timedelta(hours=24))
    today = xlys.now().strftime("%Y-%m-%d")
    written, by_file = [], {}
    for it in (led.get("items") or {}).values():
        card, own = card_of(it, a.get("card_keywords"))
        if not card:
            continue
        if xlys.bucket(it, st)[0] not in ("ledger", "read"):
            continue   # 带截止日期的别人的事仍可能在待确认区，不能据此写成自己的进展
        done = app.is_done(it, st, led)[0]   # 自动了结（state.auto）和手动完成一样，记一次“已了结”
        target = root / card / "动态.md"
        for key, text in events_for(it, own, done, since, legacy_until):
            if key in seen:
                continue
            if first and key.endswith(":done"):
                seen.add(key)
                continue   # 第一次运行：以前就了结的只记账，不补写
            by_file.setdefault(target, {})[key] = (card, text)
    for target, batch in by_file.items():
        if not target.is_file() or target.resolve() != target:
            continue   # 不跨卡跟随链接，也不把没写成的变化记作成功
        old = target.read_text(encoding="utf-8")
        lines = []
        for key, (card, text) in batch.items():
            # 内容与事件标记一起追加。落盘后若回执保存中断，下次只补回执。
            marker = f"<!-- xlys:{hashlib.sha256(key.encode()).hexdigest()[:24]} -->"
            if marker not in old:
                lines.append(f"- {today} 《心里有数》清点：{text}。 {marker}")
                written.append(f"{card}：{text}")
        if dry:
            continue
        if lines:
            # 只追加，不创建；检查后文件被移走或换成链接也不能写到别处。
            fd = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(("" if old.endswith("\n") or not old else "\n") + "\n".join(lines) + "\n")
                f.flush()
                os.fsync(f.fileno())
        seen.update(batch)
    if not dry:
        xlys.write_json(receipt, {"since": since, "updated": xlys.iso(),
                                  "legacy_until": legacy_until, "seen": sorted(seen)})
    return written


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    lines = run(dry="--dry-run" in argv)
    for line in lines:
        print(("会写 " if "--dry-run" in argv else "动态 ← ") + line)
    if not lines:
        print("没有要记的变化（或 config 里没有打开 assistant.writeback）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
