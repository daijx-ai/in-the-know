"""公司任务中心与项目周会。逐字稿用完即清理，仅向当轮扫描提供分工片段。"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from dialogues import MASK, SENSITIVE
import xlys


def query(cfg, account, *args, cwd=None):
    p = subprocess.run([cfg["lark_cli"], *args, "--account", account, "--as", "user", "--json"],
                       cwd=cwd, check=True, capture_output=True, timeout=90)
    doc = json.loads(p.stdout)
    if not doc.get("ok"):
        raise ValueError("读取失败")
    return doc["data"]


def excerpts(text, names):
    speaker = stamp = None
    for line in text.splitlines():
        match = re.fullmatch(r"(.+?)\s+(\d+:\d{2}:\d{2})(?:\.\d+)?", line.strip())
        if match:
            speaker, stamp = match.groups()
            continue
        line = line.strip()
        if not line or not stamp or SENSITIVE.search(line):
            continue
        if speaker in names or any(n in line for n in names):
            yield {"at": stamp, "self": speaker in names, "text": MASK.sub("…", line)[:260]}


def meeting(cfg, m, names):
    with tempfile.TemporaryDirectory() as tmp:
        query(cfg, cfg["lark_account"], "minutes", "+detail", "--minute-tokens", m["token"],
              "--transcript", "--output-dir", "./out", cwd=tmp)
        files = list(Path(tmp, "out").rglob("*.txt"))
        if len(files) != 1:
            raise ValueError("未取得对应逐字稿")
        return list(excerpts(files[0].read_text(encoding="utf-8"), names))


def collect(cfg):
    start = xlys.iso()
    gaps, tasks, meetings = [], [], []
    errors = (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError)
    tasks_ok = False
    try:
        data = query(cfg, "company", "task", "+get-my-tasks", "--complete=false", "--page-all")
        for t in data["items"] or []:
            if SENSITIVE.search(t["summary"]):
                gaps.append("有敏感任务未摘录")
                continue
            tasks.append({"ref": "task:" + t["guid"], "title": MASK.sub("…", t["summary"])[:100], "due": t.get("due")})
        if data.get("has_more"):
            gaps.append("任务列表还有下一页")
        tasks_ok = True
    except errors:
        gaps.append("公司任务中心读取不完整")
    names = [n for n in cfg.get("me_names", []) if n and not re.search("说话人|发言人|speaker|所有人|全体", n, re.I)]
    snap = xlys.read_json(xlys.path("raw", "minutes", "latest.json")) or {}
    if not snap or not names:
        gaps.append("缺录音快照或本人姓名")
    for m in snap.get("minutes", []):
        if not any(word in m["title"] for word in cfg.get("work_meetings", [])):
            continue
        try:
            rows = meeting(cfg, m, names)
            if not rows:
                gaps.append("一场会议未匹配到本人，请核说话人")
            meetings.append({"ref": m["token"], "title": m["title"], "start": m["start"], "mentions": rows})
        except errors:
            gaps.append("一场会议未取得逐字稿")
    result = {"tasks": tasks, "meetings": meetings}
    digest = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[:16]
    note = "。".join(gaps)
    state = "ok" if not gaps else "warn" if tasks_ok or meetings else "fail"
    xlys.write_json(xlys.path("raw", "company", "latest.json"),
                    dict(result, scan_id=digest, scanned=start, state=state, note=note))
    return xlys.scanlog_row("company", start, state, read=f"{len(tasks)} 条直接分配，{len(meetings)} 场周会",
                            range_="未完成任务与近期项目周会", found=len(tasks) + sum(len(m["mentions"]) for m in meetings),
                            note=note or "公司任务中心与周会分工分别核对，片段条数不等于任务数。")
