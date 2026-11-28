#!/bin/zsh
# 构建并打成发布用的 zip：macapp/build/In-the-Know-<版本>.zip（通用二进制 + 内置引擎，ad-hoc 签名）。
# 一键安装脚本 install.sh 从 GitHub Release 取这个 zip。
set -euo pipefail
root="${0:A:h:h}"
"$root/scripts/build.sh" >/dev/null
app="$root/build/心里有数.app"
ver="$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$app/Contents/Info.plist")"
zip="$root/build/In-the-Know-$ver.zip"
rm -f "$zip"
/usr/bin/ditto -c -k --keepParent --sequesterRsrc "$app" "$zip"
print -r -- "$zip"
