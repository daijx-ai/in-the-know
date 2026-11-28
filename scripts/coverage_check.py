#!/usr/bin/env python3
"""微信覆盖检查：分档里该读的群，上次读到是不是太久以前。退出码 0 = 都跟上了；1 = 有落下的（逐个列出，怎么补也写了）。

为什么有它：扫描说明里写了每一档的群都要读，但模型会只读一部分就收工；光靠文字守不住，所以写成检查：extract.md 第 2 步读完微信后跑它；早间推送也用它提醒“哪些群没读到”。
“从未”可能是群名简写对不上全名：用 mcp__wechat__wechat_list_chatrooms(query=…) 查全名后读，读完游标会记全名。
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

LIMIT_H = {"自己读": 30, "自己读 + 后台补记": 30, "只要变更与点名": 30}


def behind() -> list:
    led = xlys.read_json(xlys.path("ledger.json")) or {}
    cur = led.get("wechat_cursor") or {}
    tiers = (xlys.load_config().get("wechat") or {}).get("tiers") or {}
    now = xlys.now()
    out = []
    for tier, limit in LIMIT_H.items():
        for g in tiers.get(tier, []):
            key = next((c for c in cur if g in c or c in g), None)
            t = xlys.parse_time(cur.get(key)) if key else None
            hours = None if not t else (now - t).total_seconds() / 3600
            if hours is None or hours > limit:
                out.append({"group": g, "tier": tier, "hours": hours})
    return out


def main() -> int:
    rows = behind()
    for r in rows:
        age = "从未读到（可能群名对不上，先用 wechat_list_chatrooms 查全名）" if r["hours"] is None else f"{r['hours']:.0f} 小时没读"
        print(f"落下 [{r['tier']}] {r['group']}：{age}。按分档补读到现在，写进候选文件的 wechat_cursor。")
    print(f"共 {len(rows)} 个群落下")
    return 1 if rows else 0


if __name__ == "__main__":
    sys.exit(main())
