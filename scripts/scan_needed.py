#!/usr/bin/env python3
"""每日扫描的前置检查（Orca --precheck 用）：退出码 0 = 该跑，非 0 = 跳过。

为什么有它：Orca 把“模型连接断开、什么都没写”的运行也标成 completed（实际发生过），
不能靠它判断今天扫没扫成。这里看真实产物：今天的 duty-notes.json 和路线文件都在，才算扫过。
还要网络通：连不上模型服务就别启动，免得又是一次空跑。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

DEFAULT_MODEL_URL = "https://api.anthropic.com/"


def done_today() -> bool:
    today = xlys.now().date()
    notes = xlys.read_json(xlys.path("duty-notes.json")) or {}
    gen = xlys.parse_time(notes.get("generated"))
    route = xlys.path("route", f"{today:%Y%m%d}.json")
    # 06:00 之前跑的算夜里补的，不顶替早上那一轮（夜里的微信要早上再收一次）
    return bool(gen and gen.astimezone(xlys.TZ).date() == today and gen.astimezone(xlys.TZ).hour >= 6 and route.exists())


def online(model_url: str) -> bool:
    try:
        p = subprocess.run(["curl", "-s", "-o", "/dev/null", "-m", "8", "-w", "%{http_code}", "--", model_url],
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


def verdict(model_url: str = DEFAULT_MODEL_URL) -> tuple[int, str]:
    if running():
        return 3, "上一轮扫描还在跑，跳过"
    if done_today():
        return 1, "今天已有简报和路线，跳过补跑。各来源是否读全请看简报。"
    if not online(model_url):
        return 2, "连不上模型服务，跳过，等下一次"
    return 0, "今天还没扫成，可以跑"


def archive_timeuse() -> None:
    """顺手把“时间去哪了”的两个来源存档。放这里是因为这个检查每小时在 Orca 里跑一次、不调模型，
    而且 Orca 有读系统应用使用记录的权限，本机服务没有。存不成不影响该不该扫描的结论。"""
    try:
        import timeuse
        timeuse.archive()
    except Exception as e:  # noqa: BLE001
        print(f"时间存档没做成：{e}", file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-url", default=DEFAULT_MODEL_URL,
                        help="本次扫描使用的模型服务地址")
    args = parser.parse_args()
    archive_timeuse()
    code, msg = verdict(args.model_url)
    # 记下这次检查的结论：扫描没跑成时，简报据此说明原因（brief.stale_scan_note）
    xlys.write_json(xlys.path("scan-precheck.json"), {"at": xlys.iso(), "code": code, "msg": msg})
    print(msg); sys.exit(code)
