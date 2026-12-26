#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
test "$(uname -sm)" = "Darwin arm64"
sw_vers
uname -m
version=${2:-$(python .github/release.py version)}
dmg=$(python -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve(strict=True))' "$1")
name="XMU-Fit-v${version}-macOS-arm64"
test "$(basename "$dmg")" = "$name.dmg"
(cd "$(dirname "$dmg")" && shasum -a 256 -c "$name.sha256")
hdiutil verify "$dmg"
mkdir -p .publish
work=$(mktemp -d "$PWD/.publish/macos-install.XXXXXX")
mounted=false
cleanup() {
  if "$mounted"; then hdiutil detach "$work/mount"; fi
  rm -rf "$work"
}
trap cleanup EXIT
mkdir "$work/mount" "$work/Installed Apps" "$work/profile"
export FITNESS_OFFLINE_STORAGE=1
export LOCALAPPDATA="$work/profile"
export TZ=Asia/Shanghai
hdiutil attach -readonly -nobrowse -mountpoint "$work/mount" "$dmg"
mounted=true
apps=("$work/mount/"*.app)
test "${#apps[@]}" -eq 1
test -L "$work/mount/Applications"
test "$(readlink "$work/mount/Applications")" = /Applications
ditto "$work/mount/XMU Fit.app" "$work/Installed Apps/XMU Fit.app"
hdiutil detach "$work/mount"
mounted=false
app="$work/Installed Apps/XMU Fit.app"
codesign --verify --deep --strict "$app"
codesign --display --verbose=2 "$app"
python backend/macos/verify_bundle.py "$app" "$version"
python backend/macos/verify.py "$app"
xcrun clang -fobjc-arc -framework AppKit -framework WebKit backend/macos/verify_web.m -o "$work/check-web"
python backend/macos/verify_web.py "$work/Installed Apps" "$work/check-web"
python -c 'from pathlib import Path; allowed={"packages","Windows","macOS"}; root=Path("release"); extra=[p.name for p in root.iterdir() if p.name not in allowed or not p.is_dir()] if root.exists() else []; assert not extra, extra'
