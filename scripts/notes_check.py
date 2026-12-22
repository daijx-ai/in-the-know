#!/usr/bin/env python3
"""检查每日扫描写的 duty-notes.json：规则写在 extract.md 第 7 步，但光靠文字守不住（实际出现过大半条目没写 actor），
所以写成检查，扫描写完 duty-notes 必须跑到通过。退出码 0 = 通过；1 = 有必须改的。每条报错都写了怎么改。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

ACTORS = {"you", "say", "ai", "wait"}


RECORDING_RULE = (
    "引用录音时，在 advance 条目写 recording，含 kind（summary 或 transcript）、ref（妙记标题和时间）、"
    "speaker（self / other / unknown）和 confirmed（布尔值）。只有核过逐字稿且本人明确表态才可写 true。"
    "AI 摘要、他人建议和本人考虑中的想法都不能当成本人决定或了结证据。没用录音写 recording: null。"
)


def has_recording_ref(r: dict) -> bool:
    ref = r.get("ref")
    return isinstance(ref, str) and bool(re.search(r"\S.*[ ·，、]\d{1,2}:[0-5]\d", ref))


def recording_confirmed(r: dict) -> bool:
    return (r.get("kind") == "transcript" and r.get("speaker") == "self" and r.get("confirmed") is True
            and has_recording_ref(r))


def recording_view(a: dict) -> dict:
    """只根据声明过的来源降级，不能从自由文本推断说话人或承诺。旧版无字段照常读。"""
    r = a.get("recording")
    if r is None:
        return a
    r = r if isinstance(r, dict) else {}
    ref = str(r.get("ref") or "录音出处待核")
    if recording_confirmed(r):
        return {**a, "did": f"{a.get('did') or '本人已确认'}（逐字稿 · {ref}）"}
    basis = "AI 摘要，说话人待核" if r.get("kind") == "summary" else {
        "other": "他人发言", "self": "本人提及"
    }.get(str(r.get("speaker")), "说话人待核")
    view = {**a, "did": f"{ref} · {basis}，未确认是你的决定。", "settle": None}
    if a.get("settle") or r.get("confirmed"):
        view.update(actor="say", you="这条录音里的建议是否采纳？")
    return view


def check(notes: dict, require_recording: bool = False) -> tuple[list, list]:
    errs, warns = [], []
    bundles = {b.get("id"): b.get("ids") or [] for b in notes.get("bundles") or []}
    for iid, a in (notes.get("advance") or {}).items():
        you = (a.get("you") or "").strip()
        s = a.get("settle")
        r = a.get("recording")
        if require_recording and "recording" not in a and (s or (a.get("actor") == "say" and a.get("did"))):
            errs.append(f"{iid}：拍板或了结的依据缺 recording。{RECORDING_RULE}")
        if r is not None:
            if (not isinstance(r, dict) or r.get("kind") not in ("summary", "transcript")
                    or r.get("speaker") not in ("self", "other", "unknown")
                    or not isinstance(r.get("confirmed"), bool) or not has_recording_ref(r)):
                errs.append(f"{iid}：录音出处或归属不全。{RECORDING_RULE}")
            elif not recording_confirmed(r) and (s or r["confirmed"]):
                errs.append(f"{iid}：录音缺少本人明确确认的逐字稿和时间。保留待核，confirmed 写 false，settle 写 null。")
        if not s and a.get("actor") not in ACTORS:
            errs.append(f"{iid}：缺 actor。写 you / say / ai / wait 之一（谁来动下一步）；已经办完或过去了就写 settle。")
        if isinstance(s, dict):
            if s.get("kind") not in ("done", "moot"):
                errs.append(f"{iid}：settle.kind 只能是 done 或 moot。")
            if len((s.get("evidence") or "").strip()) < 8:
                errs.append(f"{iid}：settle 没有证据。写“谁、何时、原话”；拿不准就把 settle 写成 null。")
            if "点完成" in you:
                errs.append(f"{iid}：已经写了 settle，you 里就别再让他“点完成”。you 写成空串或真正剩下的那一步。")
            if "ids" in s and not (isinstance(s["ids"], list) and s["ids"] and all(isinstance(i, str) for i in s["ids"])
                                   and set(s["ids"]) <= set(bundles.get(iid, [iid]))):
                errs.append(f"{iid}：settle.ids 要写成本组成员 id 的列表，只列证据确实覆盖到的成员；拿不准就把 settle 写成 null。")
            if "ids" not in s and len(bundles.get(iid, [])) > 1:
                errs.append(f"{iid}：合并的一组写了 settle，要加 ids，只列证据确实覆盖到的成员 id（几条都覆盖就全列上）；"
                            "没列到的不会被替他了结。拿不准就把 settle 写成 null。")
        if "/Users/" in you or "~/Library" in you:
            errs.append(f"{iid}：you 里有文件路径。路径放进 artifact，you 只写他要做的那一步。")
        if len(you) > 80:
            warns.append(f"{iid}：you 有 {len(you)} 字，超过 80。只留最后一步，背景挪到 did。")
    return errs, warns


def unchecked_minutes(snapshot: dict, led: dict) -> list:
    reviewed = set()
    for it in led.get("items", {}).values():
        if it.get("source") == "minutes" and it.get("by") in ("ai", "user"):
            reviewed.add(it["source_ref"])
        for ref in it.get("refs", []):
            if ref.get("source") == "minutes" and ref.get("reviewed") in ("ai", "user"):
                reviewed.add(ref["source_ref"])
    return [t["source_ref"] for m in snapshot.get("minutes", []) for t in m.get("todos", [])
            if t["source_ref"] not in reviewed]


def main() -> int:
    errs, warns = check(xlys.read_json(xlys.path("duty-notes.json")) or {},
                        require_recording=xlys.load_config()["sources"].get("minutes", False))
    if xlys.load_config()["sources"].get("minutes"):
        pending = unchecked_minutes(xlys.read_json(xlys.path("raw", "minutes", "latest.json")) or {},
                                    xlys.read_json(xlys.path("ledger.json")) or {})
        if pending:
            errs.append(f"还有 {len(pending)} 条录音待办没逐条核归属。按原 source_ref 补 AI 候选并合并，拿不准写 unsure。"
                        + "、".join(pending))
    if xlys.load_config()["sources"].get("chats"):
        snap = xlys.read_json(xlys.path("raw", "chats", "latest.json")) or {}
        led = xlys.read_json(xlys.path("ledger.json")) or {}
        if snap.get("signals") and led.get("reviewed_chat_scan") != snap.get("scan_id"):
            errs.append("AI 对话线索还没核完。核对 raw/chats/latest.json，合并候选时带上 reviewed_chat_scan。")
    if xlys.load_config()["sources"].get("xxt"):
        snap = xlys.read_json(xlys.path("raw", "xxt", "latest.json")) or {}
        led = xlys.read_json(xlys.path("ledger.json")) or {}
        if snap.get("state") != "ok":
            warns.append("学习通未读全，请保留缺口，不能按零作业处理。")
        if snap.get("courses") and snap.get("state") != "fail" and led.get("reviewed_xxt_scan") != snap.get("scan_id"):
            errs.append("学习通还没核对。核查作业、考试和小组提交情况，合并候选时带上 reviewed_xxt_scan。")
    if xlys.load_config()["sources"].get("company"):
        snap = xlys.read_json(xlys.path("raw", "company", "latest.json")) or {}
        led = xlys.read_json(xlys.path("ledger.json")) or {}
        if (snap.get("tasks") or snap.get("meetings")) and led.get("reviewed_company_scan") != snap.get("scan_id"):
            errs.append("公司分工未核对。对照任务中心和周会逐字稿，按本人总结逐项核对，合并时带 reviewed_company_scan。")
    for w in warns:
        print("建议", w)
    for e in errs:
        print("必须改", e)
    print(f"共 {len(errs)} 处必须改、{len(warns)} 处建议")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
