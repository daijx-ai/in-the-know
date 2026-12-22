"""每日只读个人对话。仅暂存任务和回执线索，语义核对走每日扫描，不据关键词改账。"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import xlys

PROVIDERS = {"personal": "个人版 Codex", "company": "Codex Company", "neon": "Neon"}
RECEIPT = re.compile(r"(?:提交|上传|发出|发送|支付|报名|登记|入群|交付|发布|回填|签收|备案|审核)(?:已)?成功|"
                     r"(?:已|已经|刚刚|刚)(?:经|正式)?(?:提交|发给|发出|交了|发了|发送|上传|完成|报名|进群|入群|交付|回填|补交|发布|通过|支付)|不可重复提交")
PENDING = re.compile(r"仍待验证|还(?:需要|差|缺|得|没(?:有)?(?:交|发|填|提交|完成|核到))|尚未(?:提交|发送|交付|完成)|未完成[：:]|需要你|接下来.{0,8}(?:确认|提交|报名|补)")
REQUEST = re.compile(r"该填的都填好|你再用.{0,12}视角|周末.{0,25}(?:应用|选品|原型)|我(?:来|负责|答应|承诺|准备|打算|需要|明天|今天|周[一二三四五六日末])|待办|提醒我|记得|截止|"
                     r"(?:先|再|帮我|麻烦你|请你).{0,18}(?:提交|交给|填写|发给|核一下|回填|补交|跟进|确认|查一下|安排)|"
                     r"(?:取消|不用再|别再|先别|别发|别写|暂停|算了)|(?:周末|[今明后]天|下周).{0,18}(?:要|前|做|交|验证)")
SENSITIVE = re.compile(r"验证码|密钥|口令|密码|私钥|身份证|银行卡|手机号|api[ _-]?key|secret|token|bearer|cookie|password|sk[-_]", re.I)
MASK = re.compile(r"https?://[^\s）)]+|(?:/Users/|~/)\S+|[\w.+-]+@[\w.-]+|[a-zA-Z0-9_+/=-]{20,}|\d{6,}")
SYSTEM = ("<", "# AGENTS.md", "# Response annotations", "## Environment", "[运行约束]", "按 prompts/extract.md")


def signals(text, role):
    text = text.strip()
    if not text or text.startswith(SYSTEM):
        return
    text = re.sub(r"\x60\x60\x60.*?(?:\x60\x60\x60|$)", "", text, flags=re.S)
    for line in re.split(r"[\n。！？]", text):
        line = line.strip()
        if not line or line.startswith((">", "|", "{", "#", "$ ")) or SENSITIVE.search(line):
            continue
        pattern = RECEIPT.search(line) or PENDING.search(line) or (role == "user" and REQUEST.search(line))
        if not pattern:
            continue
        snippet = MASK.sub("…", line[max(0, pattern.start()-44):pattern.end()+64])
        yield ("receipt" if pattern.re is RECEIPT else "pending" if pattern.re is PENDING else "request"), snippet


def add(rows, provider, thread, when, role, text, *, session_only=False):
    for kind, snippet in signals(text, role):
        key = hashlib.sha256(f"{when if provider != 'neon' else ''}|{role}|{snippet}".encode()).hexdigest()[:16]
        ref = f"{provider}:{thread}:{key}"
        rows[ref] = {"ref": ref, "session_at" if session_only else "at": when,
                     "role": role, "kind": kind, "excerpt": snippet}


def codex(home, provider, start, end, rows, archive=None):
    root = (home / (".codex" if provider == "personal" else ".codex-company")).resolve()
    uri = (root / "state_5.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        threads = list(db.execute("SELECT id,rollout_path FROM threads WHERE source='vscode' "
                                  "AND thread_source='user' AND updated_at>=?", (int(start.timestamp()),)))
    failed = 0
    for thread, path in threads:
        try:
            file = Path(path).resolve()
            archived = archive and file.is_relative_to(Path(archive).resolve()) and file.name.endswith(f"-{thread}.jsonl")
            if (not file.is_relative_to(root) and not archived) or file.suffix != ".jsonl":
                raise ValueError("对话路径超出账号目录")
            with file.open("rb") as f:
                for raw in f:
                    if b'"response_item"' not in raw[:140] or b'"message"' not in raw[:200]:
                        continue
                    msg = json.loads(raw)
                    p = msg["payload"]
                    role = p.get("role")
                    if msg["type"] != "response_item" or p.get("type") != "message" or not (
                            role == "user" or role == "assistant" and p.get("phase") == "final_answer"):
                        continue
                    at = dt.datetime.fromisoformat(msg["timestamp"]).astimezone(xlys.TZ)
                    if start <= at <= end:
                        text = "\n".join(v["text"] for v in p["content"] if v.get("type") in ("input_text", "output_text"))
                        add(rows, provider, thread, xlys.iso(at), role, text.split("## My request for Codex:")[-1])
        except (OSError, KeyError, ValueError, TypeError):
            failed += 1
    return len(threads), failed, 0


def orca(*args):
    result = subprocess.run([str(Path.home() / "bin/orca-history"), "agent", *args, "--json"],
                            capture_output=True, check=True, timeout=20)
    return json.loads(result.stdout)["result"]


def _visible_messages(db, thread):
    """限定当前会话版本，只读对话界面可见的用户与助手正文，排除工具、隐藏项和子代理。"""
    sql = """
        SELECT i.message_role, i.payload_json
        FROM agent_session_records AS r
        JOIN journal_chat_state AS s USING(session_id)
        JOIN journal_items AS i USING(session_id, epoch)
        WHERE i.session_id=? AND json_extract(r.record_json,'$.provider')='antigravity'
          AND i.kind='message' AND i.message_role IN ('user','assistant')
          AND i.root=1 AND i.hidden=0 AND i.subagent_row=0
        ORDER BY i.ordinal
    """
    messages = []
    for role, payload in db.execute(sql, (thread,)):
        item = json.loads(payload)
        if item["body"]["role"] != role:
            raise ValueError("消息角色不一致")
        at = dt.datetime.fromtimestamp(item["observedAt"] / 1000, xlys.TZ)
        parts = item["body"]["blocks"]
        text = "\n".join(part["text"] for part in parts if part["type"] == "text")
        images = sum(part["type"] == "image-ref" for part in parts)
        if not text and not images:
            raise ValueError("未识别的消息格式")
        messages.append((at, role, text, images))
    if not messages:
        raise ValueError("本机未找到可见消息")
    return messages


def neon(start, end, rows, stats):
    agents = orca("list")["agents"]
    count = failed = limited = 0
    path = Path.home() / "Library/Application Support/Orca History Trial/agent-session-domain.db"
    stats.update(local=0, fallback=0, messages=0, image_refs=0)
    db = None
    try:
        if path.is_file():
            try:
                db = sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=3)
            except sqlite3.Error:
                pass
        for agent in agents:
            if agent.get("agent") != "antigravity":
                continue
            updated = dt.datetime.fromtimestamp(agent["updatedAt"]/1000, xlys.TZ)
            if updated < start:
                continue
            thread = agent["orcaSessionId"]
            count += 1
            if db is not None:
                try:
                    messages = _visible_messages(db, thread)
                except (sqlite3.Error, ValueError, KeyError, TypeError, OverflowError, OSError):
                    pass
                else:
                    stats["local"] += 1
                    for at, role, text, images in messages:
                        if start <= at <= end:
                            add(rows, "neon", thread, xlys.iso(at), role, text)
                            stats["messages"] += 1
                            stats["image_refs"] += images
                    continue
            # CLI 仅提供尾部记录，缺少逐条时间。即便 limited=false 也不能证明精确覆盖。
            try:
                doc = orca("read", "orca_session_id:" + thread, "--limit", "100")
                if doc["orcaSessionId"] != thread:
                    raise ValueError("会话不符")
                for entry in doc["entries"]:
                    if entry.get("kind") == "message" and entry.get("role") in ("user", "assistant"):
                        add(rows, "neon", thread, xlys.iso(updated), entry["role"], entry["text"], session_only=True)
                stats["fallback"] += 1
                limited += 1
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
                failed += 1
    finally:
        if db is not None:
            db.close()
    return count, failed, limited


def collect(cfg):
    end = xlys.now()
    start = end - dt.timedelta(days=7)
    providers = cfg.get("chat_providers") or []
    rows, notes, stats = {}, [], {}
    good = partial = False
    for provider in dict.fromkeys(providers):
        name = PROVIDERS.get(provider)
        if not name:
            partial = True
            notes.append("未识别的对话来源")
            continue
        try:
            total, failed, limited = (neon(start, end, rows, stats) if provider == "neon" else
                                      codex(Path.home(), provider, start, end, rows, (cfg.get("chat_archives") or {}).get(provider)))
            good |= total == 0 or failed < total
            partial |= bool(failed or limited)
            notes.append(f"{name} {total-failed}/{total} 个会话" + (f"，其中 {limited} 个只返回部分记录" if limited else ""))
        except (OSError, sqlite3.Error, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            partial = True
            notes.append(name + " 读取失败")
    state = "fail" if not good else "warn" if partial else "ok"
    if stats:
        notes.append(f"Neon 本机按逐条时间读到 {stats['messages']} 条对话正文，含 {stats['image_refs']} 处图片引用，未识别图片内容")
        if stats["fallback"]:
            notes.append("回退会话最多读尾部 100 条，单条时间未知")
    note = "。".join(notes) or "尚未选择账号"
    digest = hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()[:16]
    xlys.write_json(xlys.path("raw", "chats", "latest.json"),
                    {"scanned": xlys.iso(end), "neon": stats, "state": state, "note": note, "scan_id": digest, "signals": list(rows.values())})
    return xlys.scanlog_row("chats", xlys.iso(end), state, range_=f"{start:%m/%d %H:%M} – {end:%m/%d %H:%M}",
                            read=f"{len(rows)} 条待核线索", found=len(rows), note=note)
