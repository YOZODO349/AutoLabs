#!/usr/bin/env bash
# 把引擎代码 + 游戏包打成 app.tar.gz（手机 App 的 assets 里那份；手机上解到 /data/local/tmp/gamepilot/app）。
# 不含测试截图、runs/、电脑和平板的设备配置；手机的设备配置用 config/device.phone.yaml。
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT="${1:-android/app/src/main/assets/app.tar.gz}"
mkdir -p "$(dirname "$OUT")"
LIST=$(mktemp)
git ls-files -c -o --exclude-standard -z | tr '\0' '\n' \
  | grep -E '^(src/|packs/|vendor/|config/)' \
  | grep -v -E '^config/device(\.mobile)?\.yaml$|/__pycache__/|\.pyc$' > "$LIST"
STAGE=$(mktemp -d)
tar -cf - -T "$LIST" | tar -xf - -C "$STAGE"
cp config/device.phone.yaml "$STAGE/config/device.yaml"
tar -czf "$OUT" -C "$STAGE" .
rm -rf "$STAGE" "$LIST"
echo "$OUT: $(du -h "$OUT" | cut -f1)"
