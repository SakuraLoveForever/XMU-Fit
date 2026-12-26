#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
test "$(uname -sm)" = "Darwin arm64"
version=$(python .github/release.py version)
export FITNESS_OFFLINE_STORAGE=1
export TZ=Asia/Shanghai
mkdir -p .publish
work=$(mktemp -d "$PWD/.publish/macos-build.XXXXXX")
trap 'rm -rf "$work"' EXIT
export LOCALAPPDATA="$work/profile"
mkdir -p "$LOCALAPPDATA"
bash scripts/macos/test.sh
npm --prefix desktop run build -- --mode browser --outDir web
app="$work/image/XMU Fit.app"
contents="$app/Contents"
resources="$contents/Resources"
mkdir -p "$contents/MacOS" "$resources"
cp desktop/src-tauri/target/release/fitness "$contents/MacOS/"
python desktop/package_ci.py "$resources/THIRD-PARTY-NOTICES.txt"
cp LICENSE.upstream LICENSE.ddddocr "$resources/"
python backend/macos/bundle.py "$contents" "$work"

codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
ln -s /Applications "$work/image/Applications"
name="XMU-Fit-v${version}-macOS-arm64"
dmg="$work/$name.dmg"
hdiutil create -ov -fs HFS+ -format UDZO -volname "XMU Fit" -srcfolder "$work/image" "$dmg"
(cd "$work" && shasum -a 256 "$name.dmg" > "$name.sha256")
bash scripts/macos/verify_package.sh "$dmg" "$version"
mkdir -p release/macOS release/packages
cp "$dmg" release/macOS/Fitness.dmg
cp "$dmg" "$work/$name.sha256" release/packages/
(cd release/packages && shasum -a 256 -c "$name.sha256")
