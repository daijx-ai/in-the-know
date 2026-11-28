#!/usr/bin/env python3
"""检查每日扫描写的 duty-notes.json：规则写在 extract.md 第 7 步，但光靠文字守不住（实际出现过大半条目没写 actor），
所以写成检查，扫描写完 duty-notes 必须跑到通过。退出码 0 = 通过；1 = 有必须改的。每条报错都写了怎么改。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

ACTORS = {"you", "say", "ai", "wait"}


def check(notes: dict) -> tuple[list, list]:
    errs, warns = [], []
    for iid, a in (notes.get("advance") or {}).items():
        you = (a.get("you") or "").strip()
        s = a.get("settle")
        if not s and a.get("actor") not in ACTORS:
            errs.append(f"{iid}：缺 actor。写 you / say / ai / wait 之一（谁来动下一步）；已经办完或过去了就写 settle。")
        if isinstance(s, dict):
            if s.get("kind") not in ("done", "moot"):
                errs.append(f"{iid}：settle.kind 只能是 done 或 moot。")
            if len((s.get("evidence") or "").strip()) < 8:
                errs.append(f"{iid}：settle 没有证据。写“谁、何时、原话”；拿不准就把 settle 写成 null。")
            if "点完成" in you:
                errs.append(f"{iid}：已经写了 settle，you 里就别再让他“点完成”。you 写成空串或真正剩下的那一步。")
        if "/Users/" in you or "~/Library" in you:
            errs.append(f"{iid}：you 里有文件路径。路径放进 artifact，you 只写他要做的那一步。")
        if len(you) > 80:
            warns.append(f"{iid}：you 有 {len(you)} 字，超过 80。只留最后一步，背景挪到 did。")
    return errs, warns


def main() -> int:
    errs, warns = check(xlys.read_json(xlys.path("duty-notes.json")) or {})
    for w in warns:
        print("建议", w)
    for e in errs:
        print("必须改", e)
    print(f"共 {len(errs)} 处必须改、{len(warns)} 处建议")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
