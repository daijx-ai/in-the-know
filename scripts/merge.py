#!/usr/bin/env python3
"""候选 → 总账合并。稳定 ID、保留用户状态（state.json 不在这里改）、绝不删除。

用法：python3 scripts/merge.py
读取 candidates/ 里还没合并过的文件（按文件名时间顺序），写 ledger.json。
候选文件格式见 prompts/extract.md；collect.py 产出的是 *-collect.json。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

AUTHORITY = {"rule": 0, "ai": 1, "user": 2}
UPGRADE_FIELDS = ("title", "type", "dom", "whose", "reason", "confidence", "mention", "due_note")


def blank_ledger() -> dict:
    return {"version": 1, "updated": None, "items": {}, "aliases": {}, "merged_files": [], "links": {},
            "mismatches": {}, "whereabouts": None}


def load_ledger() -> dict:
    led = xlys.read_json(xlys.path("ledger.json")) or {}
    base = blank_ledger()
    base.update(led)
    return base


def clean(c: dict) -> dict:
    c = dict(c)
    if c.get("type") not in xlys.TYPES:
        c["type"] = "do"
    if c.get("dom") not in xlys.DOMS:
        c["dom"] = "个人"
    if c.get("whose") not in xlys.WHOSE:
        c["whose"] = "unsure"
    c["quote"] = (c.get("quote") or "")[:60]
    c["title"] = (c.get("title") or c["quote"] or "（没有标题）").strip()
    c["by"] = c.get("by") if c.get("by") in AUTHORITY else "ai"
    try:
        c["confidence"] = None if c.get("confidence") is None else float(c["confidence"])
    except (TypeError, ValueError):
        c["confidence"] = None
    due = c.get("due")
    c["due"] = due if isinstance(due, str) and len(due) == 10 and due[4] == "-" else None
    return c


def find_dup(c: dict, items: dict) -> dict | None:
    """跨来源同一件事：标题相似 + 日期不冲突（任一方没日期，或相差 ≤3 天）。"""
    best, bs = None, 0.0
    for it in items.values():
        if it["source"] == c["source"] or it["type"].startswith("read_") != c["type"].startswith("read_"):
            continue
        s = xlys.similar(it["title"], c["title"])
        if s < 0.6:
            continue
        if it.get("due") and c.get("due"):
            from datetime import date
            if abs((date.fromisoformat(it["due"]) - date.fromisoformat(c["due"])).days) > 3:
                continue
        if s > bs:
            best, bs = it, s
    return best


def merge_candidate(led: dict, c: dict, stats: dict) -> str:
    c = clean(c)
    at = xlys.iso()
    cid = xlys.stable_id(c["source"], c["source_ref"])
    items = led["items"]
    tid = led["aliases"].get(cid, cid)
    created = False
    if tid not in items:
        # 朝夕里没勾的日程自带确切的条目编号，不做模糊合并：短标题（例如“考试”）会被并进别的长标题，
        # 那样点“完成”会去勾错朝夕里的条目
        dup = None if (c.get("chaoxi") or {}).get("kind") == "schedule" else find_dup(c, items)
        if dup:
            led["aliases"][cid] = dup["id"]
            tid = dup["id"]
        else:
            items[tid] = {
                "id": tid, "title": c["title"], "type": c["type"], "dom": c["dom"], "due": c["due"],
                "due_note": c.get("due_note") or "", "change": c.get("change"), "quote": c["quote"],
                "source": c["source"], "source_ref": c["source_ref"], "whose": c["whose"],
                "reason": c.get("reason") or "", "confidence": c["confidence"], "mention": bool(c.get("mention")),
                "by": c["by"], "first_seen": at, "last_seen": at, "refs": [], "history": [],
                "why": c.get("why") or [], "rec": c.get("rec"), "file": c.get("file"),
            }
            created = True
            stats["new"] += 1
    it = items[tid]
    # 来源引用：全部保留
    ref = next((r for r in it["refs"] if r["cid"] == cid), None)
    if ref is None:
        ref = {"cid": cid, "source": c["source"], "source_ref": c["source_ref"], "first_seen": at}
        it["refs"].append(ref)
    ref.update(due=c["due"], quote=c["quote"], seen=at)
    primary = cid == tid
    changed = False
    if not created:
        # 判断归属：权威高的（ai > rule）不会被低的覆盖
        if AUTHORITY[c["by"]] >= AUTHORITY.get(it.get("by", "rule"), 0) and primary:
            for k in UPGRADE_FIELDS:
                if k in c and c[k] is not None and c[k] != it.get(k):
                    it[k] = c[k]
            it["by"] = c["by"]
            if c.get("why"):
                it["why"] = c["why"]
        # 截止变化：同一来源改了日期 → 直接更新；别的来源给了更早的日期 → 也更新（更晚的只进“对不上”）
        if c["due"] and c["due"] != it.get("due"):
            if primary or not it.get("due") or c["due"] < it["due"]:
                it["history"].append({"at": at, "field": "due", "old": it.get("due"), "new": c["due"],
                                      "src": f"{xlys.SOURCE_NAMES.get(c['source'], c['source'])} · {c['source_ref']}"})
                if it.get("due"):
                    it["change"] = f"截止 {it['due'][5:].replace('-', '/')} → {c['due'][5:].replace('-', '/')}"
                it["due"] = c["due"]
                changed = True
        if c.get("change") and c["change"] != it.get("change") and not any(
                h.get("field") == "change" and h.get("new") == c["change"] for h in it["history"]):
            it["history"].append({"at": at, "field": "change", "old": it.get("change"), "new": c["change"],
                                  "src": f"{xlys.SOURCE_NAMES.get(c['source'], c['source'])} · {c['source_ref']}"})
            it["change"] = c["change"]
            changed = True
    elif c.get("change"):
        it["history"].append({"at": at, "field": "change", "old": None, "new": c["change"],
                              "src": f"{xlys.SOURCE_NAMES.get(c['source'], c['source'])} · {c['source_ref']}"})
    # 来源自己知道做没做完的：朝夕勾掉了；待决清单里那一行挪走了；事项卡的“下一步”里没有这一条了
    if "completed" in c and c["source"] in ("chaoxi", "assistant"):
        it["src_done"] = bool(c["completed"])
    if c.get("chaoxi"):
        it["chaoxi"] = c["chaoxi"]
    if c.get("rec"):
        it["rec"] = c["rec"]
    it["last_seen"] = at
    if changed:
        stats["changed"] += 1
    return tid


def merge_file(led: dict, doc: dict, stats: dict) -> None:
    for c in doc.get("items", []):
        if not c.get("source") or not c.get("source_ref"):
            stats["skipped"] += 1
            continue
        merge_candidate(led, c, stats)
    led["links"].update(doc.get("links") or {})
    for mm in doc.get("mismatches") or []:
        if mm.get("title"):
            mid = mm.get("id") or ("mm-ai-" + xlys.stable_id("mm", mm["title"])[1:])
            mm = {**mm, "id": mid, "kind": mm.get("kind") or "ai", "first_seen": led["mismatches"].get(mid, {}).get("first_seen") or xlys.iso()}
            led["mismatches"][mid] = mm
    if isinstance(doc.get("wechat_cursor"), dict):
        led.setdefault("wechat_cursor", {}).update(doc["wechat_cursor"])
    if doc.get("whereabouts"):
        led["whereabouts"] = doc["whereabouts"]
    for row in doc.get("scans") or []:
        if row.get("source") in xlys.SOURCES:
            row.setdefault("finished", doc.get("generated") or xlys.iso())
            row.setdefault("started", row["finished"])
            xlys.append_jsonl(xlys.path("scanlog.jsonl"), row)


def halt_check(led: dict) -> None:
    """停止条件：任一启用来源连续 3 天 fail → 停用每日 AI 扫描（本机定时任务或 Orca 自动化），并在 scanlog 里标出来（页面会显示）。"""
    import subprocess
    cfg = xlys.load_config()
    log = xlys.read_jsonl(xlys.path("scanlog.jsonl"))
    for src in ("chaoxi", "minutes", "files", "wechat"):
        if not cfg["sources"].get(src) or not xlys.failing_streak(log, src):
            continue
        if (led.get("halted") or {}).get(src):
            continue
        aid, ok = cfg.get("automation_id"), False
        if aid == "launchd":
            try:
                import ai_scan  # noqa: PLC0415
                ok = ai_scan.disable()
            except Exception:  # noqa: BLE001
                ok = False
        elif aid:
            try:
                p = subprocess.run([cfg.get("orca_bin") or "orca", "automations", "edit", aid, "--disabled"],
                                   capture_output=True, text=True, timeout=60)
                ok = p.returncode == 0
            except Exception:  # noqa: BLE001
                ok = False
        led.setdefault("halted", {})[src] = {"at": xlys.iso(), "automation_disabled": ok}
        last = [r for r in log if r.get("source") == src][-1]
        xlys.append_jsonl(xlys.path("scanlog.jsonl"), {**last, "finished": xlys.iso(), "halted": True,
                                                         "note": (last.get("note") or "") + ("；已停用每日扫描" if ok else "；停用自动化失败，请手动停")})
        print(f"{src} 连续 3 天失败，已{'停用' if ok else '尝试停用'}每日扫描")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    led = load_ledger()
    if "--show-cursor" in argv:  # 给 AI 抽取用：各微信会话上次读到哪里
        import json
        print(json.dumps(led.get("wechat_cursor") or {}, ensure_ascii=False, indent=1))
        return 0
    done = set(led["merged_files"])
    stats = {"new": 0, "changed": 0, "skipped": 0, "files": 0}
    cdir = xlys.path("candidates", "x").parent
    for f in sorted(cdir.glob("*.json")):
        if f.name in done:
            continue
        doc = xlys.read_json(f)
        if not isinstance(doc, dict):
            print("跳过（不是合法 JSON）：", f.name)
            continue
        merge_file(led, doc, stats)
        led["merged_files"].append(f.name)
        stats["files"] += 1
    existing = {f.name for f in cdir.glob("*.json")}
    led["merged_files"] = [n for n in led["merged_files"] if n in existing]
    led["updated"] = xlys.iso()
    halt_check(led)
    xlys.write_json(xlys.path("ledger.json"), led)
    # 把和事项卡对得上的变化追加进它的 动态.md（config 里 assistant.writeback 打开才做；失败不影响总账）
    try:
        import writeback
        for line in writeback.run():
            print("动态 ←", line)
    except Exception as e:  # noqa: BLE001
        print("写回事项动态失败（总账已保存）：", e)
    # 候选文件和原始快照一样只留 14 天（已合并进总账）
    import datetime as dt
    cutoff = xlys.now() - dt.timedelta(days=14)
    for f in cdir.glob("*.json"):
        if dt.datetime.fromtimestamp(f.stat().st_mtime, xlys.TZ) < cutoff:
            f.unlink()
    print(f"merged files={stats['files']} new={stats['new']} changed={stats['changed']} skipped={stats['skipped']} total={len(led['items'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
