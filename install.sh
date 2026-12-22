#!/bin/bash
# 安装「心里有数」，可以连「朝夕」一起装（装了就自动联动）。
#
#   只装心里有数：curl -fsSL https://github.com/daijx-ai/in-the-know/releases/latest/download/install.sh | bash -s -- --only xlys
#   两个都装：    去掉末尾的 -s -- --only xlys
#
# 可选参数（用 bash -s -- <参数> 传）：
#   --ai / --no-ai   打开 / 不打开每天的 AI 扫描（需要 Claude Code）；不写时检测到 claude 会问你
#   --no-open        装完不自动打开
#   --only chaoxi|xlys  只装其中一个
# 环境变量（测试用）：INSTALL_DIR（默认 ~/Applications）、LOCAL_ZIPS（从本地目录取安装包，不联网）
set -euo pipefail

CHAOXI_REPO="daijx-ai/dawn-to-dusk"
XLYS_REPO="daijx-ai/in-the-know"
DEST="${INSTALL_DIR:-$HOME/Applications}"
LOCAL_ZIPS="${LOCAL_ZIPS:-}"
AI="ask"; OPEN=1; ONLY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --ai) AI="yes" ;;
    --no-ai) AI="no" ;;
    --no-open) OPEN=0 ;;
    --only) ONLY="${2:-}"; shift ;;
    *) echo "不认识的参数：$1"; exit 64 ;;
  esac
  shift
done

say() { printf '\033[1m%s\033[0m\n' "$*"; }
die() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 1. 系统检查
[ "$(uname -s)" = "Darwin" ] || die "只支持 macOS。"
major="$(sw_vers -productVersion | cut -d. -f1)"
[ "$major" -ge 15 ] || die "需要 macOS 15 或更新版本（这台是 $(sw_vers -productVersion)）。"

if [ "$ONLY" != "chaoxi" ]; then
  # 心里有数的本机服务用系统自带的 python3，它随「命令行开发者工具」一起装。
  if ! /usr/bin/xcode-select -p >/dev/null 2>&1 || ! /usr/bin/python3 -c 'import sys' >/dev/null 2>&1; then
    say "心里有数需要苹果的「命令行开发者工具」（自带 python3，免费，约几百 MB）。"
    /usr/bin/xcode-select --install >/dev/null 2>&1 || true
    die "已弹出安装窗口：点「安装」，装完再运行一次这条安装命令。"
  fi
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# ---------------------------------------------------------------- 2. 下载
fetch() {  # $1 仓库  $2 文件名前缀 → 输出本地 zip 路径
  local repo="$1" prefix="$2" url
  if [ -n "$LOCAL_ZIPS" ]; then
    ls -t "$LOCAL_ZIPS"/"$prefix"-*.zip 2>/dev/null | head -1 || true
    return
  fi
  url="$(curl -fsSL "https://api.github.com/repos/$repo/releases/latest" | /usr/bin/python3 -c '
import json, sys
prefix = sys.argv[1]
for a in json.load(sys.stdin).get("assets", []):
    if a["name"].startswith(prefix + "-") and a["name"].endswith(".zip"):
        print(a["browser_download_url"]); break
' "$prefix")"
  [ -n "$url" ] || return 0
  curl -fL --progress-bar "$url" -o "$work/$prefix.zip"
  echo "$work/$prefix.zip"
}

# ---------------------------------------------------------------- 3. 安装一个应用
install_app() {  # $1 zip  $2 应用名（不带 .app）  $3 bundle id
  local zip="$1" name="$2" bid="$3" target="$DEST/$2.app"
  mkdir -p "$DEST" "$work/x-$bid"
  /usr/bin/ditto -x -k "$zip" "$work/x-$bid"
  [ -d "$work/x-$bid/$name.app" ] || die "安装包里没有 $name.app：$zip"
  if pgrep -f "$target/Contents/MacOS/" >/dev/null 2>&1; then
    osascript -e "tell application id \"$bid\" to quit" >/dev/null 2>&1 || true
    for _ in $(seq 1 20); do pgrep -f "$target/Contents/MacOS/" >/dev/null 2>&1 || break; sleep 0.5; done
  fi
  # 应用退出后本机服务还在后台跑：一起停掉，不然升级后用的还是旧版，要等重启电脑
  pkill -f "$target/Contents/Resources/engine/scripts/serve.py" >/dev/null 2>&1 || true
  if [ -e "$target" ]; then  # 旧版本放进废纸篓，可以拖回来
    mv "$target" "$HOME/.Trash/$name-旧版-$(date +%Y%m%d-%H%M%S).app"
  fi
  /usr/bin/ditto "$work/x-$bid/$name.app" "$target"
  /usr/bin/xattr -dr com.apple.quarantine "$target" 2>/dev/null || true
  /usr/bin/codesign --verify --deep --strict "$target" || die "$name.app 校验没通过，没有装上。"
  say "✓ $name 装到了 $target"
}

if [ "$ONLY" != "xlys" ]; then
  say "下载朝夕…"
  z="$(fetch "$CHAOXI_REPO" "Dawn-to-Dusk")"
  [ -n "$z" ] && [ -f "$z" ] || die "没拿到朝夕的安装包（https://github.com/$CHAOXI_REPO/releases）。"
  install_app "$z" "朝夕" "com.djx.chaoxi"
fi
if [ "$ONLY" != "chaoxi" ]; then
  say "下载心里有数…"
  z="$(fetch "$XLYS_REPO" "In-the-Know")"
  [ -n "$z" ] && [ -f "$z" ] || die "没拿到心里有数的安装包（https://github.com/$XLYS_REPO/releases）。"
  install_app "$z" "心里有数" "com.djx.xinliyoushu"
fi

# ---------------------------------------------------------------- 4. 打开、登录时启动
XLYS_BIN="$DEST/心里有数.app/Contents/MacOS/Xinliyoushu"
ENGINE="$DEST/心里有数.app/Contents/Resources/engine"
if [ "$OPEN" = 1 ]; then
  [ "$ONLY" = "xlys" ] || open "$DEST/朝夕.app"
  if [ "$ONLY" != "chaoxi" ]; then
    "$XLYS_BIN" --login on >/dev/null 2>&1 || true
    sleep 1
    open "$DEST/心里有数.app"
  fi
fi

# ---------------------------------------------------------------- 5. 每天的 AI 扫描（可选）
# 只装心里有数的，由菜单栏里的「开始接入」一起打开：没接来源就先开扫描，扫了也是空的。
[ "$ONLY" = "xlys" ] && [ "$AI" = "ask" ] && AI="no"
if [ "$ONLY" != "chaoxi" ] && [ "$AI" != "no" ]; then
  has_claude=""
  for c in "$(command -v claude 2>/dev/null || true)" "$HOME/.local/bin/claude" "$HOME/.claude/local/claude" /opt/homebrew/bin/claude /usr/local/bin/claude; do
    [ -n "$c" ] && [ -x "$c" ] && { has_claude="$c"; break; }
  done
  if [ -n "$has_claude" ]; then
    if [ "$AI" = "ask" ]; then
      ans=""
      if [ -r /dev/tty ]; then
        printf '检测到 Claude Code（%s）。要打开每天 07:30 的 AI 扫描吗？[y/N] ' "$has_claude"
        read -r ans </dev/tty || ans=""
      fi
      case "$ans" in y|Y|yes|是) AI="yes" ;; *) AI="no" ;; esac
    fi
    if [ "$AI" = "yes" ]; then
      PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 "$ENGINE/scripts/ai_scan.py" enable || say "AI 扫描没打开，之后可以再试：/usr/bin/python3 \"$ENGINE/scripts/ai_scan.py\" enable"
    fi
  elif [ "$AI" = "yes" ]; then
    say "没找到 Claude Code 的 claude 命令，AI 扫描先不开。装好以后运行：/usr/bin/python3 \"$ENGINE/scripts/ai_scan.py\" enable"
  fi
fi

echo
say "装好了。"
[ "$ONLY" = "xlys" ] || echo "· 朝夕：菜单栏图标 → 加日程和清单。想开机自动打开：朝夕「设置 → 其他」里打开「登录后打开朝夕」。"
if [ "$ONLY" = "xlys" ]; then
  echo "· 点菜单栏里的心里有数 →「开始接入」，Claude Code 会一步步带你接上微信。"
  echo "· 菜单栏里的数字 = 要你动手的事。"
elif [ "$ONLY" != "chaoxi" ]; then
  echo "· 心里有数：菜单栏里的数字 = 要你动手的事。它每 30 分钟读一次朝夕，过了点没勾的事会收进来；在这里点「完成」，朝夕那条会一起勾上。"
  echo "· 要让它读微信：点心里有数 →「设置 → 来源 → 接入或调整来源…」。"
fi
echo "· 第一次打开时 macOS 会问能不能发通知，点允许。"
