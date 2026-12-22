#!/usr/bin/env python3
"""心里有数 · 自动了结：AI 已经查到证据说办完了（或事情已经过去）的，不再等他点“完成”。

来源：duty-notes.json 的 advance[<id>].settle = {"kind": "done" | "moot", "evidence": "谁、何时、原话"}。
旧数据兜底：没有 settle 字段、而 you 去掉空白后就是“点完成（就行）。”的，按 done 了结，证据取 did。
  - advance 里写了 settle 键（哪怕是 null）就以它为准，不再套兜底。
  - 只用新鲜的值班记录（同 duty.py：36 小时内）。

写到 state.json 的 auto：{成员 id: {kind, evidence, at, via, title, dom, due}}，bundle 落到每个成员上。
app.is_done() 把 auto 当作完成，所以值班页、清单页、路线、事项卡动态都按“已完成”处理。
撤销：对它 reopen（记进 state["kept"]，以后不再自动了结），或者 /api/undo 撤掉这一轮（同样记进 kept）。
替他结掉的事在朝夕里有对应的一条（清单、一次性日程、排进去的），会在朝夕里一并勾上，撤销时一起取消；不发消息、不动 ledger.json。幂等：已经了结的不会再记一次。
合并的一组只结证据覆盖到的成员（covered）；其余成员在值班页各自单列。

用法：python3 scripts/settle.py --dry-run   只打印会了结哪些、各自证据，不写任何文件
      python3 scripts/settle.py --apply     记进 state.json（一步可撤销）
"""
from __future__ import annotations

import copy
import datetime as dt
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


_DATES = (re.compile(r"(?<!\d)(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})(?!\d)"),
          re.compile(r"(?<![\d/.\-年])()(\d{1,2})月(\d{1,2})(?![\d月])"),
          re.compile(r"(?<![\d/.\-])()(\d{1,2})/(\d{1,2})(?![\d/])"))
_EXTEND = re.compile(r"(?:延期|推迟|顺延|延长|宽限|延)[到至]\s*(?:(\d{4})[-./年])?(\d{1,2})[/月.\-](\d{1,2})(?!\d)")


def _dates(text: str) -> set:
    """文字里写到的日期 (年或 None, 月, 日)：2026-12-15、2026年12月15日、12月15日、12月15交、12/15。"""
    return {(int(y) if y else None, int(m), int(d)) for p in _DATES for y, m, d in p.findall(text or "")
            if 1 <= int(m) <= 12 and 1 <= int(d) <= 31}


# 整条里出现就不推延期：问句、条件、仍按原截止或撤回、审批/申请/取消这类延期状态。“未接入”“查不到”这类说别的能力的负词不在内。
_REVERSE = re.compile(r"[?？]|吗|是否|能否|可否|如果|若|假如|要是|万一|的话|视情况|看情况|原计划|原定|按原|仍|依然|依旧|照旧|还是按"
                      r"|维持|不变|恢复|撤回|撤销|取消|作废|驳回|拒|审批|批准|批复|获批|[未没不待]批|获准|准许|核准|确认|待定|未定|申请")
# 写着延期的那一句里出现就不用：否定、待定、推测。
_HEDGE = re.compile(r"不|没|未|无|别|勿|非|待|尚|暂|或|可能|也许|大概|估计")
_CLAUSE = re.compile(r"[^，,。；;！!\n]+")
_LEAD = re.compile(r"^(?:可以|可|已经|已|均|都|统一|一律|最后|最终|全部)+|(?:可以|可|已经|已|均|都|统一|一律)+$")
_THING = re.compile(r"(?:作业|报告|论文|材料|交付|提交|上交|截止|期限|稿|调研|任务|作品|方案)$")


def _iso(s: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(s) if s else None
    except (TypeError, ValueError):
        return None


def text_deadline(text: str, date: str | None) -> str | None:
    """原文用肯定句明确写了这件交付“延到/延期至 X”时返回 X（ISO），只用于显示，不改总账。

    先看整条：有问句、条件、仍按原截止、撤回、审批/申请/取消/待确认等反向证据就不用。
    再看写着延期的那一句：有否定、待定、推测就不用；“延到”前面说的是别的事（例如“会议延期至”）也不用。
    只认一个合法日期、且晚于 date。拿不准一律返回 None，保留原来较早的截止。"""
    base = _iso(date)
    text = text or ""
    if not base or _REVERSE.search(text):
        return None
    clauses = [(c.start(), c.end(), c.group()) for c in _CLAUSE.finditer(text)]
    found = set()
    for hit in _EXTEND.finditer(text):
        start, _, clause = next(c for c in clauses if c[0] <= hit.start() < c[1])
        if _HEDGE.search(clause):
            return None
        subject = _LEAD.sub("", _LEAD.sub("", re.sub(r"[\s“”‘’\"'「」『』《》]", "", text[start:hit.start()])))
        if subject and not _THING.search(subject):
            return None
        y, m, d = hit.groups()
        try:
            found.add(dt.date(int(y or base.year), int(m), int(d)))
        except ValueError:
            return None
    if len(found) != 1:
        return None
    x = found.pop()
    return x.isoformat() if x > base else None


def cover_ids(v, bd_ids) -> set | None:
    """settle.ids 合法（非空列表、全是本组成员 id）时返回它，否则 None。"""
    if isinstance(v, list) and v and all(isinstance(i, str) for i in v) and set(v) <= set(bd_ids):
        return set(v)
    return None


def _fits(m: dict, ref: str | None) -> bool:
    ds = _dates(f"{m['date'] or ''} {m['title']} {m['note']}")
    r = _iso(ref)
    if not ref:
        return not ds
    if not r:
        return False   # 组日期不合法：不算覆盖
    return all(y in (None, r.year) and (mm, dd) == (r.month, r.day) for y, mm, dd in ds)


def covered(a: dict | None, members: list, group: list, ref: str | None) -> set | None:
    """一组事项的了结证据覆盖到哪些成员（members 是还没结的，group 是全组、含已结掉的）；没有可用的了结返回 None。

    写了 settle.ids：只算写到的成员；ids 不是本组成员 id 的非空列表就一条都不算。
    没写 ids：只有全组是同一条通知的几份副本（规整后标题完全相同、日期都等于组日期 ref）才算。
    标题相近也不算（“报告 2-1 / 2-2”“提交 / 提交后还要交纸质版”是不同的交付）；
    几件不同的事（考试、实践、另交的作业，哪怕同一天）一条都不算，也不拿整组的证据给剩下的成员补结。"""
    if not decide(a):
        return None
    s = a.get("settle") if isinstance(a.get("settle"), dict) else {}
    if "ids" in s:
        ids = cover_ids(s["ids"], [g["id"] for g in group])
        return {m["id"] for m in members if m["id"] in ids} if ids else set()
    if len(group) > 1:
        if len({xlys.norm(g["title"]) for g in group}) != 1 or not all(_fits(g, ref) for g in group):
            return set()
    return {m["id"] for m in members}


def plan() -> list:
    led, st, notes = app.load_ledger(), app.load_state(), duty.load_notes()
    now = xlys.now()
    things, _, _ = duty._entries(led, st, notes, now)
    items = app.all_items(led, st)
    kept = st.get("kept") or {}
    out = []
    for e in things:
        if e["done"] or e.get("schedule_note"):
            continue   # 改期后无法核实对应实例，不能凭旧建议再替他勾掉
        s = decide(e.get("advance"))
        if not s:
            continue
        if any(items[i].get("chat_progress") for i in e["ids"]):
            # 对话只提供线索。要自动了结，必须另有对应整个事项的独立证据。
            source = ((e.get("advance") or {}).get("settle") or {}).get("verified_by")
            if source not in ("user", "system") or len(s["evidence"]) < 8:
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
        st = app.load_state()
        before = copy.deepcopy(st)
        at = xlys.iso()
        ids = []
        for r in rows:
            for i in r["ids"]:
                st["auto"][i] = {"kind": r["kind"], "evidence": r["evidence"], "at": at, "via": r["id"],
                                 "title": r["title"], "dom": r["dom"], "due": r["due"], "basis": r["basis"]}
                ids.append(i)
        inverse = _tick_chaoxi(st)
        if not ids and st == before:
            return []
        if ids:
            u = app.load_undo()
            u.append({"label": f"自动了结 {len(rows)} 件", "at": at, "state": before, "inverse": inverse, "auto_settle": ids})
            app.save_undo(u)
        app.save_state(st)
    return rows


def _tick_chaoxi(st: dict) -> list:
    """替他结掉的事在朝夕里有对应的一条，就在朝夕里也勾上（不然心里有数结了，朝夕还在提醒）。返回怎么撤回。
    以前结掉但没勾成的，这次补勾。失败不影响本地了结，只记到 scanlog 备注里。"""
    cfg = xlys.load_config()
    inverse = []
    if not app.chaoxi_on(cfg):
        return inverse
    items = app.all_items(app.load_ledger(), st)
    for i, rec in st["auto"].items():
        it = items.get(i)
        link = app.chaoxi_link(it, st) if it else None
        if not link or "chaoxi" in rec:
            continue
        try:
            rec["chaoxi"] = app._tick(link, inverse, st, cfg)
        except app.ChaoxiError as e:
            xlys.append_jsonl(xlys.path("scanlog.jsonl"), xlys.scanlog_row("chaoxi", xlys.iso(), "warn",
                              note=f"替你结掉的「{it.get('title', '')[:20]}」没能在朝夕里勾上：{e}"))
    return inverse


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
