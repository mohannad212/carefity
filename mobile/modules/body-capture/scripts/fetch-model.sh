#!/usr/bin/env bash
# Downloads MediaPipe's Pose Landmarker lite (Apache-2.0) into the module, checked by sha256.
# Run before `pod install` (the podspec bundles ios/models/*.task). Idempotent.
set -euo pipefail
cd "$(dirname "$0")/../ios/models"
URL=https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task
SHA=59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a
FILE=pose_landmarker_lite.task
if [ -f "$FILE" ] && echo "$SHA  $FILE" | shasum -a 256 -c --status; then exit 0; fi
curl -sfL -o "$FILE.part" "$URL"
echo "$SHA  $FILE.part" | shasum -a 256 -c --status || { rm -f "$FILE.part"; echo "sha256 mismatch for $FILE" >&2; exit 1; }
mv "$FILE.part" "$FILE"
