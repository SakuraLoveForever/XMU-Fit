#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
test "$(uname -sm)" = "Darwin arm64"
export FITNESS_OFFLINE_STORAGE=1
export TZ=Asia/Shanghai
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export LOCALAPPDATA="$work/profile"
mkdir -p "$LOCALAPPDATA"
python tests/run.py test_captcha_solver test_booking test_desktop_bridge test_runtime_macos test_platform_support test_macos_web test_local_web
npm --prefix desktop run build -- --mode browser --outDir web
app="$work/image/XMU Fit.app"
contents="$app/Contents"
resources="$contents/Resources"
mkdir -p "$contents/MacOS" "$resources" desktop/dist-mac
cp desktop/src-tauri/target/release/fitness "$contents/MacOS/"
python desktop/package_ci.py "$resources/THIRD-PARTY-NOTICES.txt"
cp LICENSE.upstream LICENSE.ddddocr "$resources/"
python backend/macos/bundle.py "$contents" "$work"
web="XMU Fit 网页版.app"
codesign --force --sign - "$work/image/$web"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
ln -s /Applications "$work/image/Applications"
dmg=desktop/dist-mac/XMU-Fit-macOS-arm64.dmg
hdiutil create -ov -fs HFS+ -format UDZO -volname "XMU Fit" -srcfolder "$work/image" "$dmg"
hdiutil verify "$dmg"
mkdir -p "$work/mount"
hdiutil attach -readonly -nobrowse -mountpoint "$work/mount" "$dmg"
mkdir "$work/Installed Apps"
for name in "XMU Fit.app" "$web"; do
  ditto "$work/mount/$name" "$work/Installed Apps/$name"
  codesign --verify --deep --strict "$work/Installed Apps/$name"
done
hdiutil detach "$work/mount"
python backend/macos/verify.py "$work/Installed Apps/XMU Fit.app"
xcrun clang -fobjc-arc -framework AppKit -framework WebKit backend/macos/verify_web.m -o "$work/check-web"
python backend/macos/verify_web.py "$work/Installed Apps" "$work/check-web"
(cd desktop/dist-mac && shasum -a 256 *.dmg > XMU-Fit-macOS-arm64.sha256)
