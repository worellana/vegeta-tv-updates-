#!/usr/bin/env bash
# VegetaTV auto-update: checks the bootstrap server, rebuilds the battery-
# optimised APK from the official release and publishes it to GitHub. Devices
# update themselves through the in-app dialog (DESCARGAR), which points at
# releases/latest/download/VegetaTV.apk.
#
# Usage: ./auto_update.sh [--force]
# Exit codes: 0 = up to date or published, 1 = error.
set -euo pipefail

ROOT="${VEGETA_ROOT:-/home/worellana/dev/android/vegeta}"
BOOTSTRAP="http://vegetatvoficial.duckdns.org/bootstrap.php"
WORK="$ROOT/work"
# When a GitHub repo is configured, in-app updates download from its latest
# release instead of the official server (see patch_apk.py --update-url).
GH_REPO="${VEGETA_GH_REPO:-$(cat "$HOME/.config/vegeta/github_repo" 2>/dev/null || true)}"
UPDATE_URL=""
[[ -n "$GH_REPO" ]] && UPDATE_URL="https://github.com/${GH_REPO}/releases/latest/download/VegetaTV.apk"
FORCE=0
[[ "${1:-}" == "--force" ]] && FORCE=1

mkdir -p "$WORK"
exec 9>"$WORK/.auto_update.lock"
flock -n 9 || { echo "another run in progress"; exit 0; }

log() { echo "[$(date '+%F %T')] $*"; }

latest_built() { # newest optimized artifact in the project root, 0 if none
  if [[ -n "${VEGETA_BUILT:-}" ]]; then echo "$VEGETA_BUILT"; return; fi
  local v
  v=$(ls -1 "$ROOT"/VegetaTV_*_battery_optimized.apk 2>/dev/null \
      | grep -E 'VegetaTV_[0-9]+_battery_optimized\.apk$' \
      | sed -E 's#.*/VegetaTV_([0-9]+)_battery_optimized\.apk#\1#' | sort -n | tail -1)
  echo "${v:-0}"
}

built=$(latest_built)
log "newest local artifact: versionCode $built"

# ---------------------------------------------------------------- server check
probe=$built

# The server answers HTTP 426 for outdated clients, so -f would discard the
# very JSON we need; validate the body instead.
resp=$(curl -sS -m 30 -H "X-Vegeta-Version-Code: $probe" "$BOOTSTRAP?v=$(date +%s%3N)" 2>/dev/null) || true
if [[ -z "${resp:-}" ]] || ! python3 -c 'import json,sys; json.loads(sys.argv[1])' "$resp" 2>/dev/null; then
  log "ERROR: bootstrap unreachable or invalid response"; exit 1
fi

read -r min_code latest_name apk_sha apk_size apk_url <<<"$(python3 - "$resp" <<'PY'
import json, sys
d = json.loads(sys.argv[1])
print(d.get("minimum_version_code", 0), d.get("latest_version_name", ""), d.get("sha256", ""), d.get("apk_size", 0), d.get("apk_url", ""))
PY
)"
log "server minimum_version_code: $min_code"

need_build=0
[[ "$min_code" -gt "$built" ]] && need_build=1
[[ "$FORCE" == 1 ]] && need_build=1

if [[ "$need_build" == 0 ]]; then
  log "up to date (versionCode $built)"
  exit 0
fi

if [[ "$need_build" == 1 ]]; then
  ver=$min_code
  if [[ "$FORCE" == 1 && "$min_code" -le "$built" ]]; then ver=$built; fi
  official="$WORK/VegetaTV_${ver}_official.apk"

  if [[ -z "${apk_url:-}" ]]; then
    log "ERROR: response carries no apk_url"; exit 1
  fi
  if ! echo "$apk_sha  $official" | sha256sum -c - >/dev/null 2>&1; then
    log "downloading $apk_url"
    curl -fL --retry 3 --connect-timeout 20 -o "$official.part" "$apk_url" || {
      log "ERROR: download failed"; exit 1; }
    mv "$official.part" "$official"
  fi
  echo "$apk_sha  $official" | sha256sum -c - >/dev/null || { log "ERROR: sha256 mismatch"; exit 1; }
  log "official apk verified (expected $apk_size bytes)"

  unsigned="$WORK/vegeta_${ver}_unsigned.apk"
  patch_args=("$official" "$WORK/auto_dec" "$unsigned")
  [[ -n "$UPDATE_URL" ]] && patch_args+=(--update-url "$UPDATE_URL")
  python3 "$ROOT/tools/patch_apk.py" "${patch_args[@]}" \
    || { log "ERROR: patch failed"; exit 1; }

  rm -rf "$WORK/signed_auto"
  java -jar "$ROOT/tools/uber-apk-signer.jar" -a "$unsigned" -o "$WORK/signed_auto" --allowResign \
    >/dev/null || { log "ERROR: signing failed"; exit 1; }

  signed=$(ls -t "$WORK"/signed_auto/*debugSigned.apk | head -1)
  cp "$signed" "$ROOT/VegetaTV_${ver}_battery_optimized.apk"
  built=$ver
  log "built VegetaTV_${ver}_battery_optimized.apk"
fi

final="$ROOT/VegetaTV_${built}_battery_optimized.apk"
[[ "$built" -gt 0 && -f "$final" ]] || { log "ERROR: no usable artifact"; exit 1; }

# The TV is 32-bit and its /data partition is nearly full, so the universal APK
# does not fit there: build a variant without the other ABIs, and fall back to
# dropping the unused VLC engine if even that is too large.
make_tv_variant() { # [$1 = novlc] -> prints signed apk path
  local tag="${1:-full}" unsigned signed
  unsigned="$WORK/vegeta_${built}_tv_${tag}_unsigned.apk"
  if [[ "$tag" == "novlc" ]]; then
    python3 "$ROOT/tools/make_tv_apk.py" "$final" "$unsigned" --no-vlc >/dev/null || return 1
  else
    python3 "$ROOT/tools/make_tv_apk.py" "$final" "$unsigned" >/dev/null || return 1
  fi
  rm -rf "$WORK/signed_tv_var"
  java -jar "$ROOT/tools/uber-apk-signer.jar" -a "$unsigned" -o "$WORK/signed_tv_var" --allowResign >/dev/null || return 1
  signed=$(ls -t "$WORK"/signed_tv_var/*debugSigned.apk | head -1)
  echo "$signed"
}

# ------------------------------------------------------------------- publish
# Upload universal + TV artifacts to the user's GitHub repo when a token exists.
if [[ -n "${GITHUB_TOKEN:-}" || -f "$HOME/.config/vegeta/github_token" ]]; then
  if [[ ! -f "$WORK/.published_${built}" ]]; then
    # Stable asset names: releases/latest/download/VegetaTV.apk is what the
    # patched in-app updater fetches, so every release must carry these names.
    cp "$final" "$WORK/VegetaTV.apk"
    assets=("$WORK/VegetaTV.apk")
    tvpub=$(make_tv_variant 2>/dev/null) || tvpub=""
    if [[ -n "$tvpub" ]]; then
      cp "$tvpub" "$WORK/VegetaTV-tv.apk"
      assets+=("$WORK/VegetaTV-tv.apk")
    fi
    log "publishing versionCode $built to GitHub"
    if python3 "$ROOT/tools/publish_github.py" "$built" "${latest_name:-$built}" "${assets[@]}"; then
      touch "$WORK/.published_${built}"
    else
      log "WARN: GitHub publish failed (install continues)"
    fi
  fi
fi

echo "$built" > "$WORK/auto_update.version"
log "done: artifact versionCode $built"
exit 0
