#!/usr/bin/env bash
# Build a native Mac application alongside the user's existing Python checkout.
set -euo pipefail
MODE="${1:-run}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
NAME="MAAStory"
ID="local.bd2.MAAStory"
BUNDLE="$ROOT/dist/$NAME.app"
CONTENTS="$BUNDLE/Contents"
BINARY="$CONTENTS/MacOS/$NAME"
case "$MODE" in
    run|--debug|--logs|--telemetry|--verify|--build-only) ;;
    *) echo "usage: $0 [run|--debug|--logs|--telemetry|--verify|--build-only]" >&2; exit 2 ;;
esac
if [[ "$MODE" != "--build-only" ]]; then
    pkill -x "$NAME" 2>/dev/null || true
fi

# Keep module caches within the build tree, including for the icon generator.
export CLANG_MODULE_CACHE_PATH="$ROOT/macOS/.build/ModuleCache"
export SWIFTPM_MODULECACHE_OVERRIDE="$CLANG_MODULE_CACHE_PATH"
mkdir -p "$CLANG_MODULE_CACHE_PATH"
build=(swift build --package-path macOS)
if [[ "${STORY_RELEASE_BUILD:-0}" == 1 ]]; then build+=(-c release); fi
if [[ "${STORY_LOCAL_BUILD:-0}" == 1 ]]; then build+=(--disable-sandbox); fi
"${build[@]}"
SOURCE="$("${build[@]}" --show-bin-path)/$NAME"
mkdir -p "$CONTENTS/MacOS" "$CONTENTS/Resources"
install -m 755 "$SOURCE" "$BINARY"
if [[ ! -f "$CONTENTS/Resources/Story.icns" || script/make_icon.swift -nt "$CONTENTS/Resources/Story.icns" ]]; then
    swift script/make_icon.swift "$CONTENTS/Resources/Story.icns"
fi
cat > "$CONTENTS/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key><string>$NAME</string>
    <key>CFBundleIdentifier</key><string>$ID</string>
    <key>CFBundleName</key><string>MAA Story</string>
    <key>CFBundleDisplayName</key><string>MAA Story</string>
    <key>CFBundleIconFile</key><string>Story.icns</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.1.1</string>
    <key>CFBundleVersion</key><string>3</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
    <key>NSLocalNetworkUsageDescription</key><string>读取你指定的本地模型服务的模型列表。</string>
    <key>NSPrincipalClass</key><string>NSApplication</string>
    <key>CFBundleDevelopmentRegion</key><string>zh_CN</string>
    <key>CFBundleLocalizations</key><array><string>zh-Hans</string><string>zh-Hant</string><string>en</string></array>
</dict>
</plist>
PLIST
# macOS presents the permission prompt in its own preferred app language.
for locale in zh-Hans zh-Hant en; do
    case "$locale" in
        zh-Hans) reason="读取你指定的本地模型服务的模型列表。" ;;
        zh-Hant) reason="讀取你指定的本機模型服務所提供的模型清單。" ;;
        en) reason="Fetch the list of models from the local model server you select." ;;
    esac
    folder="$CONTENTS/Resources/$locale.lproj"
    mkdir -p "$folder"
    printf '"NSLocalNetworkUsageDescription" = "%s";\n' "$reason" > "$folder/InfoPlist.strings"
done
if [[ "${STORY_RELEASE_BUILD:-0}" == 1 ]]; then strip -S "$BINARY"; fi
codesign --force --sign - "$BUNDLE"
case "$MODE" in
    --build-only) echo "$BUNDLE" ;;
    --debug) lldb -- "$BINARY" ;;
    --logs|--telemetry)
        /usr/bin/open -n "$BUNDLE"
        /usr/bin/log stream --info --style compact --predicate "process == \"$NAME\" OR subsystem == \"$ID\"" ;;
    --verify)
        /usr/bin/open -n "$BUNDLE"
        sleep 1
        pgrep -x "$NAME" >/dev/null ;;
    run) /usr/bin/open -n "$BUNDLE" ;;
esac
