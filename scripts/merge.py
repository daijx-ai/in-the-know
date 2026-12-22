#!/usr/bin/env python3
"""候选 → 总账合并。稳定 ID、保留用户状态（state.json 不在这里改）、绝不删除。

用法：python3 scripts/merge.py [--keep-going]
有候选文件写坏时：别的文件照常入账，坏的那份不动并打印原因，退出码 1（写它的 AI 据此改好再跑）；
--keep-going 给页面和菜单栏的刷新用，坏文件不算这次刷新失败。
读取 candidates/ 里还没合并过的文件（按文件名时间顺序），写 ledger.json。
候选文件格式见 prompts/extract.md；collect.py 产出的是 *-collect.json。
"""
from __future__ import annotations

import copy
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coverage_check  # noqa: E402
import xlys  # noqa: E402

AUTHORITY = {"rule": 0, "ai": 1, "user": 2}
UPGRADE_FIELDS = ("title", "type", "dom", "whose", "reason", "confidence", "mention", "due_note", "work_next", "work_order")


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
    if c.get("dom") in ("工作", xlys.load_config().get("work_name")):
        c["dom"] = "实习"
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
    if c["source"] in ("chats", "company", "xxt", "study"):
        return None
    best, bs = None, 0.0
    for it in items.values():
        if it["source"] in ("chats", "company", "study", c["source"]) or it["type"].startswith("read_") != c["type"].startswith("read_"):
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
    # 对话回执只能挂在指定原条目上。未核对的 AI 答复不能凭相似标题认领任务。
    cid = xlys.stable_id(c["source"], c["source_ref"])
    items = led["items"]
    tid = led["aliases"].get(cid, cid)
    chat_new = c["source"] == "chats" and tid not in items
    chat_ref = c.get("chat_ref") or (c["source_ref"] if chat_new else None)
    if chat_ref:
        snap = xlys.read_json(xlys.path("raw", "chats", "latest.json")) or {}
        signal = next((s for s in snap.get("signals", []) if s["ref"] == chat_ref), None)
        if not signal or (chat_new and (chat_ref != c["source_ref"] or signal["role"] != "user" or signal["kind"] == "receipt")):
            raise ValueError("对话引用不在本次线索中，或误将回复、回执作为新任务。请核对 source_ref 和 chat_ref。")
        if chat_new:
            c["quote"] = signal["excerpt"][:60]
        c.pop("chaoxi", None)
        c.pop("completed", None)
    xxt_ref = c["source_ref"] if c["source"] == "xxt" else c.get("xxt_ref")
    if xxt_ref:
        snap = xlys.read_json(xlys.path("raw", "xxt", "latest.json")) or {}
        match = [a for group in snap.get("courses", {}).values() for rows in group.values()
                 for a in rows if a.get("ref") == xxt_ref]
        if (snap.get("state") not in ("ok", "warn") or len(match) != 1
                or (c["source"] != "xxt" and (tid != cid or tid not in items))):
            raise ValueError("学习通引用无法核实，请对照本轮课程和原任务重新核对。")
        entry = match[0]
        submitted = entry["status"] in ("已提交", "待批阅", "已批阅", "已完成")
        if c["source"] == "xxt":
            if submitted and tid not in items:
                raise ValueError("已提交的作业只作进展证据，请勿另建催交。")
            c["quote"] = (entry["title"] + " " + entry["status"])[:60]
            if "小组" in entry["title"] and not submitted and c.get("whose") == "mine":
                raise ValueError("小组作业须先确认是否已由组员提交。")
        c.pop("chaoxi", None)
        c.pop("completed", None)
    created = False
    if c["source"] == "company" and tid not in items:
        work = xlys.read_json(xlys.path("raw", "company", "latest.json")) or {}
        task_refs = {t["ref"] for t in work.get("tasks", [])}
        anchored = any(c["source_ref"].startswith(f"{m['ref']}·{entry['at']}·")
                       for m in work.get("meetings", []) for entry in m["mentions"])
        if c["source_ref"] not in task_refs and not anchored:
            raise ValueError("公司任务缺少依据。请使用任务 ref 或会议 ref·逐字稿时间码·项目简称。")
    elif c.get("chat_ref") and c["source"] != "chats" and (tid != cid or tid not in items):
        raise ValueError("进展请沿用总账主条目的来源和 source_ref，不能凭回复另建任务。")
    if tid not in items:
        # 朝夕里没勾的日程自带确切的条目编号，不做模糊合并：短标题（例如“考试”）会被并进别的长标题，
        # 那样点“完成”会去勾错朝夕里的条目
        cx = c.get("chaoxi") or {}
        if cx.get("kind") == "schedule":
            # 同一条朝夕日程（改过期又过点没勾，occurrence 换了日期）还是原来那件挂念
            dup = next((x for x in items.values() if cx.get("item_id") and (x.get("chaoxi") or {}).get("item_id") == cx["item_id"]), None)
        else:
            dup = find_dup(c, items)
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
    if created and c.get("work_next") and c.get("dom") == "实习":
        it["work_next"] = c["work_next"]
        it["work_order"] = c.get("work_order", 99)
    if chat_ref and it.get("by") != "user":
        it["chat_progress"] = {"ref": chat_ref, "role": signal["role"], "kind": signal["kind"],
                               "at": signal.get("at"), "session_at": signal.get("session_at")}
    if xxt_ref and it.get("by") != "user":
        prev = it.get("xxt_progress") or {}
        if (prev.get("ref"), prev.get("status")) != (xxt_ref, entry["status"]):
            it["history"].append({"at": at, "field": "xxt_status", "old": prev.get("status"),
                                  "new": entry["status"], "src": "学习通 · " + xxt_ref})
        it["xxt_progress"] = {"ref": xxt_ref, "status": entry["status"], "at": snap["scanned"]}
    # 来源引用：全部保留
    ref = next((r for r in it["refs"] if r["cid"] == cid), None)
    if ref is None:
        ref = {"cid": cid, "source": c["source"], "source_ref": c["source_ref"], "first_seen": at}
        it["refs"].append(ref)
    ref.update(due=c["due"], quote=c["quote"], seen=at)
    if c["source"] == "minutes" and c["by"] in ("ai", "user"):
        ref["reviewed"] = c["by"]
    if c["source"] == "minutes" and c["by"] == "rule" and c.get("mention"):
        it["mention"] = True
    # 同一条朝夕日程换了日期：以朝夕为准，日期直接跟着改
    primary = cid == tid or bool((c.get("chaoxi") or {}).get("item_id")
                                 and (c.get("chaoxi") or {}).get("item_id") == (it.get("chaoxi") or {}).get("item_id"))
    changed = False
    if not created:
        # 判断归属：权威高的（ai > rule）不会被低的覆盖
        if AUTHORITY[c["by"]] >= AUTHORITY.get(it.get("by", "rule"), 0) and primary:
            for k in UPGRADE_FIELDS:
                if ((it.get("chat_progress") or it.get("xxt_progress"))
                        and c["by"] != "user" and not (xxt_ref or chat_ref)
                        and (k in ("title", "reason", "due_note") or it.get("whose") == "past")):
                    continue  # 重读原催办消息不能抹掉已经核对的进展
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
                if it.get("due") and c["source"] != "study":   # 复习块每天自动重排，不算“改了截止”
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
    elsewhere = c.get("gone") and any(r["source"] != c["source"] for r in it["refs"])
    if elsewhere:
        it.pop("chaoxi", None)   # 别处也提过这件事：朝夕里删了那条，事情还在
    elif "completed" in c and c["source"] in ("chaoxi", "assistant", "study"):
        it["src_done"], it["src_gone"] = bool(c["completed"]), bool(c.get("gone"))
    if c.get("chaoxi") and not elsewhere:
        it["chaoxi"] = c["chaoxi"]
    if c.get("rec"):
        it["rec"] = c["rec"]
    it["last_seen"] = at
    if changed:
        stats["changed"] += 1
    return tid


def advance_wechat_cursor(led: dict, doc: dict) -> None:
    """只推进同批已完整读取的微信进度。失败或缺页时保留补读起点。"""
    rows = [r for r in doc.get("scans") or [] if r.get("source") == "wechat"]
    if len(rows) == 1:
        row = rows[0]
        meta = row.get("coverage") or {}
        end = xlys.recorded_time(row.get("finished"), xlys.now())
        if (coverage_check.visible_read(row, end) and meta.get("status") == "partial_missing_key"
                and isinstance(meta.get("missing_key_shards"), list) and meta["missing_key_shards"]
                and isinstance(meta.get("read_groups"), list) and row["state"] == "warn"):
            points = led.setdefault("wechat_visible_cursor", {})
            missing = sorted(str(s) for s in meta["missing_key_shards"])
            for group in meta.get("read_groups") or []:
                if not isinstance(group, str) or not group.strip():
                    continue
                until = xlys.recorded_time(meta.get("until"), end)
                before = xlys.recorded_time((points.get(group) or {}).get("until"), end)
                if until and (not before or until > before):
                    points[group] = {"until": xlys.iso(until), "missing": missing}
            return
    updates = doc.get("wechat_cursor")
    if not isinstance(updates, dict) or not updates:
        return
    if not rows:
        return
    now = xlys.now()
    end = None
    for row in rows:
        finished = xlys.recorded_time(row.get("finished", doc.get("generated")), now)
        coverage = row.get("coverage")
        status = coverage.get("status") if isinstance(coverage, dict) else coverage
        # 多条回执共用一份游标，无法把部分失败安全地归给某一个群。
        if (row.get("halted") or coverage_check._gap(row, finished)
                or isinstance(status, str) and status.startswith("partial_")):
            return
        if end is None or finished > end:
            end = finished
    current = led.setdefault("wechat_cursor", {})
    for group, value in updates.items():
        if not isinstance(group, str) or not group.strip():
            continue
        proposed = xlys.recorded_time(value, end)
        previous = xlys.recorded_time(current.get(group), now)
        if proposed and (previous is None or proposed > previous):
            current[group] = value
            visible = led.get("wechat_visible_cursor") or {}
            if xlys.recorded_time((visible.get(group) or {}).get("until"), proposed):
                visible.pop(group, None)


def merge_file(led: dict, doc: dict, stats: dict) -> None:
    for c in doc.get("items", []):
        if not c.get("source") or not c.get("source_ref"):
            stats["skipped"] += 1
            continue
        merge_candidate(led, c, stats)
    if doc.get("reviewed_xxt_scan"):
        snap = xlys.read_json(xlys.path("raw", "xxt", "latest.json")) or {}
        if snap.get("scan_id") != doc["reviewed_xxt_scan"] or snap.get("state") not in ("ok", "warn"):
            raise ValueError("学习通列表已变化或读取失败，请按最新列表复核。")
        led["reviewed_xxt_scan"] = snap["scan_id"]
    if doc.get("reviewed_company_scan"):
        snap = xlys.read_json(xlys.path("raw", "company", "latest.json")) or {}
        if snap.get("scan_id") != doc["reviewed_company_scan"]:
            raise ValueError("公司分工快照已经变化，请按最新线索复核。")
        led["reviewed_company_scan"] = doc["reviewed_company_scan"]
    if doc.get("reviewed_chat_scan"):
        snap = xlys.read_json(xlys.path("raw", "chats", "latest.json")) or {}
        if snap.get("scan_id") != doc["reviewed_chat_scan"]:
            raise ValueError("对话快照已经变化，请按最新线索复核。")
        led["reviewed_chat_scan"] = doc["reviewed_chat_scan"]
    led["links"].update(doc.get("links") or {})
    for mm in doc.get("mismatches") or []:
        if mm.get("title"):
            mid = mm.get("id") or ("mm-ai-" + xlys.stable_id("mm", mm["title"])[1:])
            mm = {**mm, "id": mid, "kind": mm.get("kind") or "ai", "first_seen": led["mismatches"].get(mid, {}).get("first_seen") or xlys.iso()}
            led["mismatches"][mid] = mm
    advance_wechat_cursor(led, doc)
    if doc.get("whereabouts"):
        led["whereabouts"] = doc["whereabouts"]
    for row in doc.get("scans") or []:
        if row.get("source") in ("minutes", "chats", "company", "xxt") and xlys.path("raw", row["source"], "latest.json").exists():
            continue  # 读取数量与覆盖范围由采集器记录，二次研判不能冲掉采集失败或重报数字
        if row.get("source") in xlys.SOURCES:
            row.setdefault("finished", doc.get("generated") or xlys.iso())
            row.setdefault("started", row["finished"])
            if row["source"] == "wechat" and row.get("state") == "fail" and isinstance(row.get("note"), str):
                # 候选可能把同日补跑也算一天。原候选保留，天数由 coverage_check 按日期核算。
                note = re.sub(r"（连续第\s*\d+\s*天）|连续第\s*\d+\s*天", "", row["note"])
                row = {**row, "note": note.strip("； ")}
            xlys.append_jsonl(xlys.path("scanlog.jsonl"), row)


def halt_check(led: dict) -> None:
    """停止条件：任一启用来源连续 3 天 fail → 停用 Orca 上的每日扫描，并在 scanlog 里标出来（页面会显示）。
    来源读通以后清掉标记，下次再连续失败才停得住。本机定时任务不停：一个来源坏了，别的来源还要照常读，坏的那个简报里天天写着。"""
    import subprocess
    cfg = xlys.load_config()
    log = xlys.read_jsonl(xlys.path("scanlog.jsonl"))
    for src, mark in list((led.get("halted") or {}).items()):
        if any(r.get("source") == src and r.get("state") in ("ok", "warn") and not r.get("halted")
               and (r.get("finished") or "") > (mark.get("at") or "") for r in log):
            led["halted"].pop(src)
    if cfg.get("automation_id") == "launchd":
        return
    for src in ("chaoxi", "minutes", "files", "wechat"):
        if not cfg["sources"].get(src) or not xlys.failing_streak(log, src):
            continue
        if (led.get("halted") or {}).get(src):
            continue
        aid, ok = cfg.get("automation_id"), False
        if aid:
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
    if "--show-visible-cursor" in argv:
        import json
        print(json.dumps(led.get("wechat_visible_cursor") or {}, ensure_ascii=False, indent=1))
        return 0
    if "--show-cursor" in argv:  # 给 AI 抽取用：各微信会话上次读到哪里
        import json
        print(json.dumps(led.get("wechat_cursor") or {}, ensure_ascii=False, indent=1))
        return 0
    done = set(led["merged_files"])
    stats = {"new": 0, "changed": 0, "skipped": 0, "files": 0}
    bad = 0
    cdir = xlys.path("candidates", "x").parent
    for f in sorted(cdir.glob("*.json")):
        if f.name in done:
            continue
        doc = xlys.read_json(f)
        if not isinstance(doc, dict):
            print("跳过（不是合法 JSON）：", f.name)
            continue
        # 一份候选写坏了只搁置这一份，别的照常入账；改好之后再跑一次就会补上
        trial, counted = copy.deepcopy(led), dict(stats)
        try:
            merge_file(trial, doc, counted)
        except Exception as e:  # noqa: BLE001
            bad += 1
            print(f"没合并 {f.name}：{e or type(e).__name__}")
            continue
        led, stats = trial, counted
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
    print(f"merged files={stats['files']} new={stats['new']} changed={stats['changed']} skipped={stats['skipped']} total={len(led['items'])}" + (f" bad={bad}" if bad else ""))
    return 1 if bad and "--keep-going" not in argv else 0


if __name__ == "__main__":
    sys.exit(main())
