#!/usr/bin/env bash
# Skymoney for Linux, in one file.
#   chmod +x Skymoney-linux.sh && ./Skymoney-linux.sh
#   ./Skymoney-linux.sh --add-to-menu    also adds it to the applications menu
# The first run downloads its Python packages (about 200 MB) into its own folder.
# Every download is checked against a checksum stored in this file.
set -euo pipefail
umask 077

SHA=@PAYLOAD_SHA@
BASE="${XDG_DATA_HOME:-$HOME/.local/share}/skymoney"
APP="$BASE/app-${SHA:0:12}"
SELF="$(readlink -f "${BASH_SOURCE[0]}")"
say() { printf 'Skymoney: %s\n' "$*"; }
fail() { say "$*" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || fail "please run this as your normal user, not as root."
[ "$(uname -m)" = x86_64 ] || fail "this build supports 64-bit Intel and AMD computers only."

PY=""
for c in python3.12 python3.11 python3.13 python3.14 python3; do
  if command -v "$c" >/dev/null && "$c" -I -c 'import sys, venv, ensurepip; sys.exit(not (3,11,5) <= sys.version_info[:3] < (3,15))' 2>/dev/null; then PY="$c"; break; fi
done
[ -n "$PY" ] || fail "Python 3.11.5 to 3.14 with venv is needed. On Ubuntu or Debian: sudo apt install python3 python3-venv"
VENV="$BASE/venv-@LOCK_ID@-$("$PY" -I -c 'import sys; print("%d.%d" % sys.version_info[:2])')"

mkdir -p "$BASE"
if command -v flock >/dev/null; then exec 9>"$BASE/setup.lock"; flock 9; fi

if [ ! -f "$APP/.ready" ]; then
  TMP="$(mktemp -d "$BASE/unpack.XXXXXX")"
  trap 'rm -rf "$TMP"' EXIT
  sed '1,/^__PAYLOAD__$/d' "$SELF" | base64 -d > "$TMP/app.tar.gz"
  echo "$SHA  $TMP/app.tar.gz" | sha256sum -c --status || fail "this file is damaged. Please copy it again."
  mkdir "$TMP/app"
  tar -xzf "$TMP/app.tar.gz" -C "$TMP/app" --no-same-owner
  rm -rf "$APP"
  mv "$TMP/app" "$APP"
  touch "$APP/.ready"
  rm -rf "$TMP"; trap - EXIT
fi

if [ ! -f "$VENV/.ready" ]; then
  say "first run: downloading packages. This happens once and can take several minutes."
  rm -rf "$VENV"
  "$PY" -I -m venv "$VENV"
  "$VENV/bin/python" -I -m pip install --disable-pip-version-check --require-hashes -r "$APP/requirements.lock" \
    || fail "the packages could not be installed. Check the internet connection and run this again."
  touch "$VENV/.ready"
fi

if ! ERR="$("$VENV/bin/python" -I -c 'from PyQt6 import QtWebEngineWidgets' 2>&1)"; then
  say "a system library for the window is missing: ${ERR##*ImportError: }" >&2
  fail "on Ubuntu or Debian: sudo apt install libnss3 libasound2t64 libxcb-cursor0 libxkbcommon-x11-0 libegl1 libxkbfile1 libxcomposite1 libxdamage1 libxrandr2 libxtst6"
fi
if command -v flock >/dev/null; then exec 9>&-; fi

if [ "${1:-}" = --add-to-menu ]; then
  MENU="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$MENU"
  cp "$APP/skymoney.png" "$BASE/skymoney.png"
  printf '[Desktop Entry]\nType=Application\nName=Skymoney\nExec="%s"\nIcon=%s\nCategories=Office;Finance;\n' "$SELF" "$BASE/skymoney.png" > "$MENU/skymoney.desktop"
  say "added to the applications menu."
  exit 0
fi

# -P keeps files in the current folder from being loaded as code.
export PYTHONPATH="$APP" PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
exec "$VENV/bin/python" -P -m skymoney "$@"
exit 1
__PAYLOAD__
