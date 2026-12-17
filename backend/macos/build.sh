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
python tests/run.py test_captcha_solver test_booking test_desktop_bridge test_runtime_macos test_platform_support
npm --prefix desktop run build -- --mode browser --outDir web
app="$work/image/XMU Fit.app"
contents="$app/Contents"
resources="$contents/Resources"
mkdir -p "$contents/MacOS" "$resources" desktop/dist-mac
cp desktop/src-tauri/target/release/fitness "$contents/MacOS/"
python desktop/package_ci.py "$resources/THIRD-PARTY-NOTICES.txt"
cp LICENSE.upstream LICENSE.ddddocr "$resources/"
python backend/macos/bundle.py "$contents" "$work"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
ln -s /Applications "$work/image/Applications"
dmg=desktop/dist-mac/XMU-Fit-macOS-arm64.dmg
hdiutil create -ov -fs HFS+ -format UDZO -volname "XMU Fit" -srcfolder "$work/image" "$dmg"
hdiutil verify "$dmg"
mkdir -p "$work/mount"
hdiutil attach -readonly -nobrowse -mountpoint "$work/mount" "$dmg"
ditto "$work/mount/XMU Fit.app" "$work/Installed Fit.app"
hdiutil detach "$work/mount"
codesign --verify --deep --strict "$work/Installed Fit.app"
python backend/macos/verify.py "$work/Installed Fit.app"
(cd desktop/dist-mac && shasum -a 256 *.dmg > XMU-Fit-macOS-arm64.sha256)
