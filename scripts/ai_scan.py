#!/usr/bin/env python3
"""心里有数 · 每天的 AI 扫描（可选，需要本机装了 Claude Code 的 `claude` 命令）。

用法：
  python3 scripts/ai_scan.py enable [--at 07:30]   装一个本机定时任务（launchd），每天这个时间跑一次；
                                                   --at 07:30,18:30 = 一天两次
  python3 scripts/ai_scan.py disable               卸掉定时任务
  python3 scripts/ai_scan.py status                看有没有装、上次跑得怎样
  python3 scripts/ai_scan.py run                   马上跑一次（前台，跑完退出）
  python3 scripts/ai_scan.py kick                  让定时任务自己马上跑一次（后台），用来确认没人在场时也读得到

跑的内容：无头 `claude -p`，按 prompts/extract.md（$DATA/prompts/extract.md 存在时用它）扫一遍、合并、
写值班推进和今天的路线。只读你的来源，只写 $DATA；不发消息、不写朝夕。
微信用的是你自己配好的读取工具：只放行 config.json 的 wechat.tools 里点名的只读工具（见 allowed_tools）。
打开后 config.json 的 automation_id 记为 "launchd"，页面上点“刷新”也会顺带触发一次。
"""
from __future__ import annotations

import argparse
import os
import plistlib
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xlys  # noqa: E402

SELF = Path(__file__).resolve()
LABEL = "com.xinliyoushu.daily-scan"
LOCK_HOURS = 2
TIMEOUT_MIN = 45
TOOLS = ["Bash(python3 scripts/*)", "Read", "Write", "Edit", "Glob", "Grep"]

# 名字里带这些动作的工具会改东西或往外发，写进 config 也不放行
_WRITES = set("send reply post publish forward delete remove clear revoke recall withdraw write update edit create add set mark "
              "invite kick join quit accept upload click tap type press input execute exec run".split())
_SHELLS = set("sh bash zsh python python3 node npx ruby perl osascript env sudo curl wget open xargs eval".split())


def readonly_tool(name: str) -> bool:
    """无人值守时能不能放行：要么是点名的 MCP 工具，要么是“命令 + 只读子命令”（例：Bash(wxread history *)）。"""
    name = str(name or "").strip()
    m = re.fullmatch(r"mcp__(.+?)__([\w.-]+)", name)
    if m:
        words = m.group(2)
    else:
        m = re.fullmatch(r"Bash\(([\w./~-]+) ([\w-]+)(?:[ :]\*)?\)", name)
        if not m or Path(m.group(1)).name in _SHELLS:
            return False
        words = m.group(2)
    return not _WRITES & {w.lower() for w in re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+", words)}


def allowed_tools(cfg: dict) -> tuple[list, list]:
    """（放行的, 没放行的）。微信没打开就不带它的工具。"""
    if not cfg["sources"].get("wechat"):
        return TOOLS, []
    names = [n for n in cfg["wechat"].get("tools") or [] if isinstance(n, str)]
    return [*TOOLS, *(n for n in names if readonly_tool(n))], [n for n in names if not readonly_tool(n)]


def agents_dir() -> Path:
    return Path(os.environ.get("XLYS_LAUNCH_AGENTS_DIR") or Path.home() / "Library/LaunchAgents")


def plist_path() -> Path:
    return agents_dir() / f"{LABEL}.plist"


def _launchctl(*args: str) -> int:
    if os.environ.get("XLYS_NO_LAUNCHCTL") == "1":
        return 0
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True).returncode


def _set_automation(value) -> None:
    p = xlys.path("config.json")
    cfg = xlys.read_json(p) or {}
    cfg["automation_id"] = value
    xlys.write_json(p, cfg)


def claude_bin() -> str | None:
    return xlys.load_config().get("claude_bin") or xlys.find_tool("claude")


def enable(at: str = "07:30") -> str:
    times = []
    for one in at.replace("，", ",").split(","):
        m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", one)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise SystemExit(f"时间不对：{at}（要 HH:MM，多个用逗号隔开）")
        times.append((int(m.group(1)), int(m.group(2))))
    times = sorted(set(times))
    if not claude_bin():
        raise SystemExit("没找到 claude 命令。先装 Claude Code（https://claude.com/claude-code）并登录一次，再打开 AI 扫描。")
    env = {"PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin:" + str(Path.home() / ".local/bin")}
    if os.environ.get("XLYS_DATA_DIR"):
        env["XLYS_DATA_DIR"] = os.environ["XLYS_DATA_DIR"]
    plist = {
        "Label": LABEL,
        "ProgramArguments": ["/usr/bin/python3", str(SELF), "run"],
        "StartCalendarInterval": [{"Hour": h, "Minute": m} for h, m in times],
        "EnvironmentVariables": env,
        "StandardOutPath": str(xlys.path("ai-scan.log")),
        "StandardErrorPath": str(xlys.path("ai-scan.log")),
        "ProcessType": "Background",
    }
    p = plist_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    uid = str(os.getuid())
    if p.exists():
        _launchctl("bootout", f"gui/{uid}/{LABEL}")
    with open(p, "wb") as f:
        plistlib.dump(plist, f)
    rc = _launchctl("bootstrap", f"gui/{uid}", str(p))
    if rc != 0:
        raise SystemExit(f"launchctl bootstrap 失败（退出码 {rc}），定时任务没装上：{p}")
    _set_automation("launchd")
    return f"已打开：每天 {_clock(times)} 跑 AI 扫描（{p}）。日志在 {xlys.path('ai-scan.log')}"


def _clock(times: list) -> str:
    return "、".join(f"{h:02d}:{m:02d}" for h, m in times)


def disable(keep_config: bool = False) -> bool:
    p = plist_path()
    existed = p.exists()
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    if existed:
        p.unlink()
    if not keep_config:
        _set_automation(None)
    return existed


def status() -> str:
    p = plist_path()
    lines = [f"定时任务：{'已装 ' + str(p) if p.exists() else '没装'}"]
    if p.exists():
        with open(p, "rb") as f:
            t = plistlib.load(f).get("StartCalendarInterval") or []
        lines.append("每天：" + _clock([(x.get("Hour", 0), x.get("Minute", 0)) for x in (t if isinstance(t, list) else [t])]))
    lines.append(f"claude：{claude_bin() or '没找到'}")
    cfg = xlys.load_config()
    if cfg["sources"].get("wechat"):
        ok, no = allowed_tools(cfg)
        lines.append(f"微信工具：放行 {len(ok) - len(TOOLS)} 个" + (f"；没放行（名字不像只读，或写法太宽）：{'、'.join(no)}" if no else ""))
    log = xlys.path("ai-scan.log")
    if log.exists():
        tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-3:]
        lines += ["最近日志："] + [f"  {x}" for x in tail]
    return "\n".join(lines)


def lock_path() -> Path:
    return xlys.path("scan-running")


def locked() -> bool:
    p = lock_path()
    return p.exists() and time.time() - p.stat().st_mtime < LOCK_HOURS * 3600


def build_prompt() -> str:
    extract = xlys.prompt_file("extract.md")
    return (f"按 {extract} 执行一次完整的每日扫描。\n"
            f"工作目录：{xlys.SRC_DIR}（命令里的 scripts/ 都相对这里）。\n"
            f"个人数据目录（$DATA）：{xlys.data_dir()}。现在是 {xlys.now():%Y-%m-%d %H:%M}（北京时间）。\n"
            "这是无人值守的后台会话：只读来源、只写 $DATA，不发任何消息、不写朝夕。做完用 3 行总结后结束。")


def run() -> int:
    if locked():
        print(f"{xlys.iso()} 上一轮还在跑（{lock_path()}），这次跳过")
        return 0
    cb = claude_bin()
    if not cb:
        print(f"{xlys.iso()} 没找到 claude 命令，跳过")
        return 1
    lock_path().write_text(xlys.iso(), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.setdefault("MCP_TIMEOUT", "120000")   # 默认只等 30 秒，机器忙时微信工具来不及连上，这一轮就读不到微信
    cfg = xlys.load_config()
    tools, refused = allowed_tools(cfg)
    if refused:
        print(f"没放行这些工具（名字不像只读，或写法太宽）：{'、'.join(refused)}")
    argv = [cb, "-p", build_prompt(), "--add-dir", str(xlys.data_dir()),
            "--permission-mode", "acceptEdits", "--allowedTools", *tools]
    model = cfg.get("ai_scan_model")
    if model:
        argv += ["--model", model]
    print(f"{xlys.iso()} 开始 AI 扫描")
    try:
        p = subprocess.run(argv, cwd=str(xlys.SRC_DIR), env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=TIMEOUT_MIN * 60)
        print((p.stdout or "").strip()[-2000:])
        if p.returncode != 0:
            print(f"claude 退出码 {p.returncode}：{(p.stderr or '').strip()[-500:]}")
        rc = p.returncode
    except subprocess.TimeoutExpired:
        print(f"超过 {TIMEOUT_MIN} 分钟，停掉了")
        rc = 1
    finally:
        try:
            lock_path().unlink()
        except FileNotFoundError:
            pass
    print(f"{xlys.iso()} 结束（{rc}）")
    return rc


def kick() -> bool:
    """从定时任务里真跑一次：权限和平时到点时一模一样，和在终端里跑不是一回事。"""
    return plist_path().exists() and _launchctl("kickstart", f"gui/{os.getuid()}/{LABEL}") == 0


def start_background() -> bool:
    """页面“刷新”用：后台起一轮，不等。已经在跑或者没有 claude 返回 False。"""
    if locked() or not claude_bin():
        return False
    log = open(xlys.path("ai-scan.log"), "a", encoding="utf-8")
    subprocess.Popen([sys.executable, str(SELF), "run"], cwd=str(xlys.SRC_DIR), stdout=log, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="心里有数 · 每天的 AI 扫描")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enable")
    e.add_argument("--at", default="07:30")
    sub.add_parser("disable")
    sub.add_parser("status")
    sub.add_parser("run")
    sub.add_parser("kick")
    a = ap.parse_args(argv)
    if a.cmd == "enable":
        print(enable(a.at))
    elif a.cmd == "disable":
        print("已关掉每天的 AI 扫描" if disable() else "本来就没装；config 里也已关掉")
    elif a.cmd == "status":
        print(status())
    elif a.cmd == "kick":
        ok = kick()
        print(f"定时任务已经开始跑，进展看 {xlys.path('ai-scan.log')}" if ok else "没启动：先用 enable 打开每天的扫描")
        return 0 if ok else 1
    else:
        return run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
