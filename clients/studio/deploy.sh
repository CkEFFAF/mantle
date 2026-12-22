#!/bin/bash
# Build clients/studio and deploy dist/ to the live server, keeping a backup of what was there.
# Usage: MANTLE_DEPLOY_HOST=root@<server> clients/studio/deploy.sh
set -euo pipefail
: "${MANTLE_DEPLOY_HOST:?Set MANTLE_DEPLOY_HOST (user@host)}"
ROOT=$(cd "$(dirname "$0")" && pwd)
python3 "$ROOT/build.py"
node "$ROOT/bundle-budget.mjs"
node --check "$ROOT/dist/app.js"
node --check "$ROOT/dist/visual-player.js"
node --input-type=module --check < "$ROOT/dist/memory-access.js"
node --input-type=module --check < "$ROOT/dist/connectors.js"
node --input-type=module --check < "$ROOT/dist/chat-activity.js"
node --input-type=module --check < "$ROOT/dist/device-pairing.js"
node --input-type=module --check < "$ROOT/dist/account-devices.js"
node --input-type=module --check < "$ROOT/dist/bot-editor.js"
node --input-type=module --check < "$ROOT/dist/model-accounts.js"
node --input-type=module --check < "$ROOT/dist/model-settings.js"
for chunk in "$ROOT"/dist/learning-surface-*.js; do
  node --input-type=module --check < "$chunk"
done
TS=$(date +%Y%m%d%H%M%S)
TMP=$(mktemp -d)
tar czf "$TMP/studio.tgz" -C "$ROOT/dist" .
scp -q "$TMP/studio.tgz" "$MANTLE_DEPLOY_HOST:/tmp/studio-$TS.tgz"
rm -rf "$TMP"
ssh "$MANTLE_DEPLOY_HOST" "set -e
mkdir -p /root/mantle-rollout-7901113/snapshots
tar czf /root/mantle-rollout-7901113/snapshots/studio-before-$TS.tgz -C /var/www/mantle-studio .
rm -rf /var/www/mantle-studio.next && mkdir -p /var/www/mantle-studio.next
tar xzf /tmp/studio-$TS.tgz -C /var/www/mantle-studio.next && rm -f /tmp/studio-$TS.tgz
cp /var/www/mantle-studio.next/memory-access.js /var/www/mantle-studio.next/connectors.js /var/www/mantle-studio.next/visual-player.js /var/www/mantle-studio.next/visual-player.html /var/www/mantle-studio/
cp /var/www/mantle-studio.next/learning-surface-*.js /var/www/mantle-studio/
cp /var/www/mantle-studio.next/device-pairing.js /var/www/mantle-studio.next/account-devices.js /var/www/mantle-studio/
cp /var/www/mantle-studio.next/bot-editor.js /var/www/mantle-studio/
cp /var/www/mantle-studio.next/model-accounts.js /var/www/mantle-studio.next/model-settings.js /var/www/mantle-studio/
cp /var/www/mantle-studio.next/app.js /var/www/mantle-studio.next/app.css /var/www/mantle-studio.next/boot.js /var/www/mantle-studio/
cp /var/www/mantle-studio.next/index.html /var/www/mantle-studio/.index.new
mv /var/www/mantle-studio/.index.new /var/www/mantle-studio/index.html
echo deployed, backup studio-before-$TS.tgz"
