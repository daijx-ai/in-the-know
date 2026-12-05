#!/usr/bin/env python3
"""每日扫描的前置检查（Orca --precheck 用）：退出码 0 = 该跑，非 0 = 跳过。

为什么有它：Orca 把“模型连接断开、什么都没写”的运行也标成 completed（实际发生过），
不能靠它判断今天扫没扫成。这里看真实产物：今天的 duty-notes.json 和路线文件都在，才算扫过。
还要网络通：连不上模型服务就别启动，免得又是一次空跑。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402


def done_today() -> bool:
    today = xlys.now().date()
    notes = xlys.read_json(xlys.path("duty-notes.json")) or {}
    gen = xlys.parse_time(notes.get("generated"))
    route = xlys.path("route", f"{today:%Y%m%d}.json")
    # 06:00 之前跑的算夜里补的，不顶替早上那一轮（夜里的微信要早上再收一次）
    return bool(gen and gen.astimezone(xlys.TZ).date() == today and gen.astimezone(xlys.TZ).hour >= 6 and route.exists())


def online() -> bool:
    try:
        p = subprocess.run(["curl", "-s", "-o", "/dev/null", "-m", "8", "-w", "%{http_code}", "https://api.anthropic.com/"],
                           capture_output=True, text=True, timeout=12)
        return p.stdout.strip() not in ("", "000")
    except Exception:  # noqa: BLE001
        return False


def running() -> bool:
    """上一轮还在跑（extract.md 第 0 步写、第 9 步删的标记，60 分钟内有效），别叠着再起一轮。"""
    import datetime as dt
    m = xlys.path("scan-running")
    if not m.exists():
        return False
    return xlys.now().timestamp() - m.stat().st_mtime < 3600


def verdict() -> tuple[int, str]:
    if running():
        return 3, "上一轮扫描还在跑，跳过"
    if done_today():
        return 1, "今天已经扫过，跳过"
    if not online():
        return 2, "连不上模型服务，跳过，等下一次"
    return 0, "今天还没扫成，可以跑"


if __name__ == "__main__":
    code, msg = verdict()
    # 记下这次检查的结论：扫描没跑成时，简报据此说明原因（brief.stale_scan_note）
    xlys.write_json(xlys.path("scan-precheck.json"), {"at": xlys.iso(), "code": code, "msg": msg})
    print(msg); sys.exit(code)
