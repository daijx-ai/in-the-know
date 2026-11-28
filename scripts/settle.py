#!/usr/bin/env python3
"""心里有数 · 自动了结：AI 已经查到证据说办完了（或事情已经过去）的，不再等他点“完成”。

来源：duty-notes.json 的 advance[<id>].settle = {"kind": "done" | "moot", "evidence": "谁、何时、原话"}。
旧数据兜底：没有 settle 字段、而 you 去掉空白后就是“点完成（就行）。”的，按 done 了结，证据取 did。
  - advance 里写了 settle 键（哪怕是 null）就以它为准，不再套兜底。
  - 只用新鲜的值班记录（同 duty.py：36 小时内）。

写到 state.json 的 auto：{成员 id: {kind, evidence, at, via, title, dom, due}}，bundle 落到每个成员上。
app.is_done() 把 auto 当作完成，所以值班页、清单页、路线、事项卡动态都按“已完成”处理。
撤销：对它 reopen（记进 state["kept"]，以后不再自动了结），或者 /api/undo 撤掉这一轮（同样记进 kept）。
不写朝夕、不发消息、不动 ledger.json。幂等：已经了结的不会再记一次。

用法：python3 scripts/settle.py --dry-run   只打印会了结哪些、各自证据，不写任何文件
      python3 scripts/settle.py --apply     记进 state.json（一步可撤销）
"""
from __future__ import annotations

import copy
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app  # noqa: E402
import duty  # noqa: E402
import xlys  # noqa: E402

KINDS = ("done", "moot")
_JUST_DONE = re.compile(r"^点完成(就行)?[。.]?$")


def decide(a: dict | None) -> dict | None:
    """一条 advance 该不该自动了结。返回 {kind, evidence, basis} 或 None。"""
    a = a or {}
    if "settle" in a:
        s = a.get("settle")
        if isinstance(s, dict) and s.get("kind") in KINDS and str(s.get("evidence") or "").strip():
            return {"kind": s["kind"], "evidence": str(s["evidence"]).strip(), "basis": "ai"}
        return None
    you = re.sub(r"\s+", "", a.get("you") or "")
    did = (a.get("did") or "").strip()
    if _JUST_DONE.match(you) and did:
        return {"kind": "done", "evidence": did, "basis": "兜底：你只需写的是“点完成就行”"}
    return None


def plan() -> list:
    led, st, notes = app.load_ledger(), app.load_state(), duty.load_notes()
    now = xlys.now()
    things, _, _ = duty._entries(led, st, notes, now)
    items = app.all_items(led, st)
    kept = st.get("kept") or {}
    out = []
    for e in things:
        if e["done"]:
            continue
        s = decide(e.get("advance"))
        if not s:
            continue
        if e["id"] in kept or any(i in kept for i in e["ids"]):
            continue   # 他撤回过：不再替他结
        ids = [i for i in e["ids"] if i in items and not app.is_done(items[i], st, led)[0]]
        if not ids:
            continue
        out.append({"id": e["id"], "title": e["title"], "dom": e["dom"], "when": e["when"],
                    "due": xlys.iso(e["at"]) if e.get("at") else None, "ids": ids, **s})
    return out


def apply() -> list:
    with app.LOCK:
        rows = plan()
        if not rows:
            return []
        st = app.load_state()
        before = copy.deepcopy(st)
        at = xlys.iso()
        ids = []
        for r in rows:
            for i in r["ids"]:
                st["auto"][i] = {"kind": r["kind"], "evidence": r["evidence"], "at": at, "via": r["id"],
                                 "title": r["title"], "dom": r["dom"], "due": r["due"], "basis": r["basis"]}
                ids.append(i)
        u = app.load_undo()
        u.append({"label": f"自动了结 {len(rows)} 件", "at": at, "state": before, "inverse": [], "auto_settle": ids})
        app.save_state(st)
        app.save_undo(u)
    _tick_chaoxi(ids)
    return rows


def _tick_chaoxi(ids: list) -> None:
    """替他结掉的事，如果本来就是朝夕里的一条一次性日程，在朝夕里也勾上（不然心里有数结了，朝夕还在提醒）。
    失败不影响本地了结，只记到 scanlog 备注里。"""
    led, st = app.load_ledger(), app.load_state()
    items = app.all_items(led, st)
    cfg = xlys.load_config()
    for i in ids:
        it = items.get(i) or {}
        cx = it.get("chaoxi") or {}
        if cx.get("kind") != "schedule" or not cx.get("item_id"):
            continue
        try:
            app.chaoxi_change("complete", app.chaoxi_link(it, st), cfg=cfg)
            st = app.load_state()
            (st["auto"].get(i) or {})["chaoxi"] = True
            app.save_state(st)
        except Exception as e:  # noqa: BLE001
            xlys.append_jsonl(xlys.path("scanlog.jsonl"), xlys.scanlog_row("chaoxi", xlys.iso(), "warn",
                              note=f"替你结掉的「{it.get('title', '')[:20]}」没能在朝夕里勾上：{e}"))


def summary(rows: list) -> str:
    return f"自动了结 {len(rows)} 件" + ("：" + "、".join(r["title"][:16] for r in rows) if rows else "")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--apply" in argv:
        rows, verb = apply(), "已了结"
    else:
        rows, verb = plan(), "会了结"
    for r in rows:
        print(f"{verb} [{r['kind']}] {r['when']} · {r['title']}（{r['id']}，{len(r['ids'])} 条）")
        print(f"   证据：{r['evidence']}")
        print(f"   依据：{'AI 写的 settle' if r['basis'] == 'ai' else r['basis']}")
    print(f"共 {len(rows)} 件" + ("" if "--apply" in argv else "（--dry-run：没有写任何文件）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
