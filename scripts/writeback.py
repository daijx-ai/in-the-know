#!/usr/bin/env python3
"""把总账里和事项卡对得上的变化，追加到那张事项卡的 动态.md。

为什么有它：事项卡的动态原来指望各个会话自觉来记，结果没人记。总账每天都会清点一遍，
所以由它顺手把“新进了什么、截止改了、哪条了结了”各记一行。只追加、不改写，同一个变化只记一次。

什么算“对得上”：
  1. 这条本来就是这张卡的“下一步”（来源是 助理目录 · 事项卡·<领域>/<事项>·…）；
  2. 别的来源的事，标题或原话里出现了 config.json 里 assistant.card_keywords 给这张卡配的关键词。

开关：config.json 里 assistant.writeback=true 且填了 assistant.cards_root 才做。merge.py 合并完会调用；
也可以单独跑：python3 scripts/writeback.py [--dry-run]
记过哪些变化存在本机数据目录的 writeback.json。第一次运行只补最近 24 小时的，不翻旧账。
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

CARD_PREFIX = "事项卡·"


def card_of(it: dict, keywords: dict) -> tuple[str | None, bool]:
    """返回（<领域>/<事项>，是不是这张卡自己的下一步）。"""
    for r in it.get("refs") or [{"source": it.get("source"), "source_ref": it.get("source_ref")}]:
        ref = str(r.get("source_ref") or "")
        if r.get("source") == "assistant" and ref.startswith(CARD_PREFIX):
            return ref[len(CARD_PREFIX):].rsplit("·", 1)[0], True
    text = f"{it.get('title') or ''}{it.get('quote') or ''}"
    for card, kws in (keywords or {}).items():
        if any(k and k in text for k in kws):
            return card, False
    return None, False


def md(d: str | None) -> str:
    return d[5:].replace("-", "/") if d else "没有日期"


def src_name(it: dict) -> str:
    return xlys.SOURCE_NAMES.get(it.get("source"), it.get("source") or "未知来源")


def events_for(it: dict, own: bool, done: bool, since: str) -> list:
    """一条总账记录现在能记的变化：[(去重键, 一句话)]。"""
    iid, title = it["id"], it.get("title") or "（没有标题）"
    out = []
    if not own and (it.get("first_seen") or "") >= since:
        due = f"，截止 {md(it['due'])}" if it.get("due") else ""
        out.append((f"{iid}:new", f"新进一条“{title}”{due}（来源：{src_name(it)}）"))
    for h in it.get("history") or []:
        if (h.get("at") or "") < since:
            continue
        if h.get("field") == "due":
            out.append((f"{iid}:due:{h.get('new')}", f"“{title}”的截止从 {md(h.get('old'))} 改到 {md(h.get('new'))}（{h.get('src') or src_name(it)}）"))
        elif h.get("field") == "change" and h.get("new"):
            out.append((f"{iid}:change:{h['new']}", f"“{title}”有变更：{h['new']}（{h.get('src') or src_name(it)}）"))
    if done:
        out.append((f"{iid}:done", f"“{title}”已了结"))
    return out


def run(dry: bool = False) -> list:
    cfg = xlys.load_config()
    a = cfg.get("assistant") or {}
    if not a.get("writeback") or not a.get("cards_root"):
        return []
    root = Path(a["cards_root"]).resolve()
    led = xlys.read_json(xlys.path("ledger.json")) or {}
    import app  # noqa: PLC0415  延迟导入：只在真要写回时才需要 state
    st = app.load_state()
    mem = xlys.read_json(xlys.path("writeback.json")) or {}
    first = "seen" not in mem
    seen = set(mem.get("seen") or [])
    since = mem.get("since") or xlys.iso(xlys.now() - dt.timedelta(hours=24))
    today = xlys.now().strftime("%Y-%m-%d")
    written, by_file = [], {}
    for it in (led.get("items") or {}).values():
        card, own = card_of(it, a.get("card_keywords"))
        if not card:
            continue
        if xlys.bucket(it, st)[0].startswith("fold"):
            continue   # 折叠掉的（别人的事、已过去的、你说过不是你的）不往卡片里记
        done = app.is_done(it, st, led)[0]   # 自动了结（state.auto）和手动完成一样，记一次“已了结”
        for key, text in events_for(it, own, done, since):
            if key in seen:
                continue
            seen.add(key)
            if first and key.endswith(":done"):
                continue   # 第一次运行：以前就了结的只记账，不补写
            target = (root / card / "动态.md").resolve()
            if root not in target.parents or not target.is_file():
                continue   # 卡片没有动态文件就不替它新建
            by_file.setdefault(target, []).append(f"- {today} 《心里有数》清点：{text}。")
            written.append(f"{card}：{text}")
    if dry:
        return written
    for target, lines in by_file.items():
        old = target.read_text(encoding="utf-8")
        with open(target, "a", encoding="utf-8") as f:
            f.write(("" if old.endswith("\n") or not old else "\n") + "\n".join(lines) + "\n")
    xlys.write_json(xlys.path("writeback.json"), {"since": since if first else mem.get("since"), "updated": xlys.iso(),
                                                  "seen": sorted(seen)})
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
