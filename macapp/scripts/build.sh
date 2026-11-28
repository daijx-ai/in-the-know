#!/bin/zsh
# 构建 macapp/build/心里有数.app：一条 swiftc、手写 Info.plist、ad-hoc 签名并校验。不需要 Xcode 工程。
set -euo pipefail
root="${0:A:h:h}"
build="$root/build"
app="$build/心里有数.app"
rm -rf "$app" "$build/AppIcon.iconset"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
# 默认出 Apple 芯片 + Intel 的通用二进制；只要本机架构时 ARCHS=arm64 ./macapp/scripts/build.sh
archs=(${=ARCHS:-arm64 x86_64})
slices=()
for arch in $archs; do
  /usr/bin/swiftc -parse-as-library -O -target "$arch-apple-macos15.0" "$root"/Sources/*.swift \
    -o "$build/Xinliyoushu-$arch" \
    -framework AppKit -framework SwiftUI -framework UserNotifications -framework ServiceManagement -framework WebKit
  slices+=("$build/Xinliyoushu-$arch")
done
/usr/bin/lipo -create "${slices[@]}" -output "$app/Contents/MacOS/Xinliyoushu"
rm -f "${slices[@]}"
# 引擎（本机服务的 Python 脚本、网页、提示词）打包进应用，装好就能用，不依赖源码目录。
engine="$app/Contents/Resources/engine"
mkdir -p "$engine"
for d in scripts web prompts; do
  /usr/bin/rsync -a --exclude __pycache__ --exclude .DS_Store --exclude build_demo_data.py "${root:h}/$d/" "$engine/$d/"
done
cp "${root:h}/LICENSE" "$app/Contents/Resources/LICENSE" 2>/dev/null || true
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>心里有数</string>
<key>CFBundleDisplayName</key><string>心里有数</string>
<key>CFBundleIdentifier</key><string>com.djx.xinliyoushu</string>
<key>CFBundleExecutable</key><string>Xinliyoushu</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.1.0</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundleDevelopmentRegion</key><string>zh-Hans</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>LSMinimumSystemVersion</key><string>15.0</string>
<key>LSUIElement</key><true/>
<key>NSHighResolutionCapable</key><true/>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST
/usr/bin/swift "$root/scripts/icon.swift" "$build"
/usr/bin/iconutil -c icns "$build/AppIcon.iconset" -o "$app/Contents/Resources/AppIcon.icns"
rm -rf "$build/AppIcon.iconset"
/usr/bin/codesign --force --deep --sign - --identifier com.djx.xinliyoushu "$app"
/usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
print -r -- "$app"
# 2026-11-25：构建副本会被系统记成“心里有数”的位置，登录项随之指到这里而不是 ~/Applications 里装好的那份。
# 每次构建完都把它从系统的应用登记里撤掉；装好的那份不受影响。
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -u "$(cd "$(dirname "$0")/.." && pwd)/build/心里有数.app" 2>/dev/null || true
