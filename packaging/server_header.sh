#!/usr/bin/env bash
# Skymoney for a server that is always on, in one file. TEST money only.
#   sudo bash Skymoney-server.sh install      install it, or update it. Your data stays
#   sudo skymoney-server connect              open it to your own devices through Tailscale
#   sudo skymoney-server status               is it running, and where
#   sudo skymoney-server new-code             forgot the password: set up the sign-in again
#   sudo skymoney-server uninstall            remove the program. Your data stays
# It runs as its own user, which cannot read your files. Every package it downloads
# is checked against a checksum stored in this file.
set -euo pipefail
umask 022

SHA=@PAYLOAD_SHA@
LOCK=@LOCK_ID@
HOME_DIR=/opt/skymoney-server
APP="$HOME_DIR/app-${SHA:0:12}"
DATA=/var/lib/skymoney
CONF=/etc/skymoney
UNIT=/etc/systemd/system/skymoney-server.service
NAME=skymoney-server
ACCOUNT=skymoney
PORT=8770
SELF="$(readlink -f "${BASH_SOURCE[0]}")"
say() { printf 'Skymoney: %s\n' "$*"; }
fail() { printf 'Skymoney: %s\n' "$*" >&2; exit 1; }
as_service() { ( cd / && runuser -u "$ACCOUNT" -- env -i PATH=/usr/bin:/bin HOME="$DATA" SKYMONEY_HOME="$DATA" PYTHONPATH="$HOME_DIR/current" PYTHONDONTWRITEBYTECODE=1 "$HOME_DIR/venv/bin/python" -P -m skymoney.server "$@" ); }
address() { [ ! -f "$CONF/server.env" ] || sed -n 's/^SKYMONEY_HOST=//p' "$CONF/server.env"; }
answers() { curl -fsS --max-time 3 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; }
wait_for_it() {
  for _ in $(seq 60); do if answers; then return 0; fi; sleep 1; done
  journalctl -u "$NAME" -n 20 --no-pager >&2 || true
  fail "it did not start. The lines above say why."
}

[ "$(id -u)" -eq 0 ] || fail "run this with sudo."

install_it() {
  [ "$(uname -m)" = x86_64 ] || fail "this build supports 64-bit Intel and AMD computers only."
  [ -d /run/systemd/system ] && command -v systemd-creds >/dev/null || fail "this needs systemd 250 or newer, as in Ubuntu 24.04."
  for c in curl openssl base64 sha256sum runuser; do command -v "$c" >/dev/null || fail "'$c' is missing. Install it with apt first."; done
  PY=""
  for c in python3.12 python3.13 python3.14 python3.11 python3; do
    if command -v "$c" >/dev/null && "$c" -I -c 'import sys, venv, ensurepip; sys.exit(not (3,11,5) <= sys.version_info[:3] < (3,15))' 2>/dev/null; then PY="$(command -v "$c")"; break; fi
  done
  [ -n "$PY" ] || fail "Python 3.11.5 to 3.14 with venv is needed. Run: sudo apt install python3 python3-venv"
  if ! systemctl is-active --quiet "$NAME" && ss -ltnH "sport = :$PORT" 2>/dev/null | grep -q .; then fail "another program already uses port $PORT."; fi

  if ! id "$ACCOUNT" >/dev/null 2>&1; then useradd --system --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin "$ACCOUNT"; fi
  install -d -m 755 "$HOME_DIR"
  install -d -m 700 -o "$ACCOUNT" -g "$ACCOUNT" "$DATA"
  install -d -m 755 "$CONF"

  if [ ! -f "$APP/.ready" ]; then
    TMP="$(mktemp -d "$HOME_DIR/unpack.XXXXXX")"
    trap 'rm -rf "$TMP"' EXIT
    sed '1,/^__PAYLOAD__$/d' "$SELF" | base64 -d > "$TMP/app.tar.gz"
    echo "$SHA  $TMP/app.tar.gz" | sha256sum -c --status || fail "this file is damaged. Please copy it again."
    mkdir "$TMP/app"
    tar -xzf "$TMP/app.tar.gz" -C "$TMP/app" --no-same-owner
    chmod -R u=rwX,go=rX "$TMP/app"
    rm -rf "$APP"; mv "$TMP/app" "$APP"; touch "$APP/.ready"
    rm -rf "$TMP"; trap - EXIT
  fi

  VENV="$HOME_DIR/venv-$LOCK-$("$PY" -I -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
  if [ ! -f "$VENV/.ready" ]; then
    say "downloading packages. This happens once and can take a few minutes."
    rm -rf "$VENV"
    "$PY" -I -m venv "$VENV"
    "$VENV/bin/python" -I -m pip install --quiet --disable-pip-version-check --no-cache-dir --only-binary=:all: --require-hashes -r "$APP/requirements.lock" \
      || fail "the packages could not be installed. Check the internet connection and run this again."
    touch "$VENV/.ready"
  fi

  # The key that opens the file with your Upstox token. Only root can read it, only on this computer,
  # and if the computer has a security chip (TPM) not even the disk alone is enough.
  if [ ! -f "$CONF/key.cred" ]; then
    how=(--with-key=host)
    if systemd-creds has-tpm2 --quiet 2>/dev/null; then how=(--with-key=host+tpm2 --tpm2-pcrs=); fi
    make_key() { ( umask 077; openssl rand 32 | systemd-creds encrypt --quiet "$@" --name=skymoney-key - "$CONF/key.cred.new" ) && systemd-creds decrypt --name=skymoney-key "$CONF/key.cred.new" - >/dev/null; }
    make_key "${how[@]}" || { rm -f "$CONF/key.cred.new"; make_key --with-key=host; } || fail "could not make the encryption key."
    chmod 600 "$CONF/key.cred.new"; mv "$CONF/key.cred.new" "$CONF/key.cred"
  fi

  systemctl stop "$NAME" 2>/dev/null || true
  ln -sfn "$APP" "$HOME_DIR/current"
  ln -sfn "$VENV" "$HOME_DIR/venv"
  if [ "$SELF" != "$HOME_DIR/skymoney-server.sh" ]; then install -m 755 "$SELF" "$HOME_DIR/skymoney-server.sh"; fi
  ln -sfn "$HOME_DIR/skymoney-server.sh" /usr/local/bin/skymoney-server
  [ -f "$CONF/server.env" ] || echo "SKYMONEY_HOST=" > "$CONF/server.env"

  cat > "$UNIT" <<UNIT_END
[Unit]
Description=Skymoney, TEST money only
After=network-online.target ollama.service
Wants=network-online.target

[Service]
User=$ACCOUNT
Group=$ACCOUNT
Environment=HOME=$DATA SKYMONEY_HOME=$DATA SKYMONEY_PORT=$PORT PYTHONPATH=$HOME_DIR/current PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EnvironmentFile=-$CONF/server.env
LoadCredentialEncrypted=skymoney-key:$CONF/key.cred
ExecStart=$HOME_DIR/venv/bin/python -P -m skymoney.server
WorkingDirectory=/
Restart=always
RestartSec=5
StateDirectory=skymoney
StateDirectoryMode=0700
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectClock=yes
ProtectControlGroups=yes
ProtectHostname=yes
ProtectKernelLogs=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
ProtectProc=invisible
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service

[Install]
WantedBy=multi-user.target
UNIT_END
  chmod 644 "$UNIT"
  CODE=""
  if [ ! -f "$DATA/gate.json" ]; then CODE="$(as_service --new-code)"; fi
  systemctl daemon-reload
  systemctl enable --quiet "$NAME"
  systemctl start "$NAME"
  wait_for_it
  for old in "$HOME_DIR"/app-* "$HOME_DIR"/venv-*; do
    case "$old" in "$APP"|"$VENV") ;; *) rm -rf "$old" ;; esac
  done
  say "installed and running. It starts by itself when this computer starts."
  [ -z "$CODE" ] || { echo; say "your setup code, needed once to create your account:"; echo; echo "    $CODE"; echo; }
  if [ -n "$(address)" ]; then say "open https://$(address)"; else say "next step: sudo skymoney-server connect"; fi
}

connect_it() {
  [ -f "$UNIT" ] || fail "install it first."
  command -v tailscale >/dev/null || fail "Tailscale is not installed. See https://tailscale.com/download/linux, then run: sudo tailscale up"
  HOST="$(tailscale status --json 2>/dev/null | python3 -I -c 'import json,sys; d=json.load(sys.stdin); print((d.get("Self") or {}).get("DNSName","").rstrip(".").lower() if d.get("BackendState")=="Running" else "")' || true)"
  [ -n "$HOST" ] || fail "Tailscale is not signed in, or MagicDNS is off. Run: sudo tailscale up"
  # Never take over something else that Tailscale already serves, and never go on the open internet
  STATE="$(tailscale serve status --json 2>/dev/null | python3 -I -c '
import json, sys
try: d = json.load(sys.stdin) or {}
except ValueError: d = {}
key, mine = sys.argv[1] + ":443", "http://127.0.0.1:" + sys.argv[2]
used = [h.get("Proxy", "other") for h in ((d.get("Web") or {}).get(key) or {}).get("Handlers", {}).values()]
print("funnel" if (d.get("AllowFunnel") or {}).get(key) else "free" if not used and "443" not in (d.get("TCP") or {}) else "mine" if used == [mine] else "used")' "$HOST" "$PORT")"
  case "$STATE" in
    funnel) fail "Tailscale Funnel is on for this address, which opens it to the whole internet. Switch it off first: sudo tailscale funnel --https=443 off" ;;
    used) fail "Tailscale already serves something else on this address. Look at: tailscale serve status" ;;
  esac
  echo "SKYMONEY_HOST=$HOST" > "$CONF/server.env"
  tailscale serve --bg --https=443 "http://127.0.0.1:$PORT" || fail "Tailscale did not accept it. If it shows a link above, open it, allow HTTPS, and run this again."
  systemctl restart "$NAME"
  wait_for_it
  say "open https://$HOST on any device that is signed in to your Tailscale."
}

status_it() {
  systemctl status "$NAME" --no-pager -n 5 || true
  if answers; then say "it answers."; else say "it does not answer."; fi
  if [ -n "$(address)" ]; then say "address: https://$(address)"; else say "not connected to Tailscale yet: sudo skymoney-server connect"; fi
}

new_code() {
  [ -f "$UNIT" ] || fail "install it first."
  systemctl stop "$NAME"
  CODE="$(as_service --new-code)" || { systemctl start "$NAME"; fail "no new code was made."; }
  systemctl start "$NAME"
  wait_for_it
  say "everybody is signed out. Trades, settings and the Upstox token are kept. Create the account again with this code:"
  echo; echo "    $CODE"; echo
}

uninstall_it() {
  HOST="$(address)"
  if [ -n "$HOST" ] && command -v tailscale >/dev/null; then tailscale serve --https=443 off 2>/dev/null || say "check 'tailscale serve status' and switch the address off there."; fi
  systemctl disable --now --quiet "$NAME" 2>/dev/null || true
  rm -f "$UNIT" /usr/local/bin/skymoney-server
  systemctl daemon-reload
  rm -rf "$HOME_DIR"
  say "removed. Your TEST trades and settings are still in $DATA and $CONF."
  say "To delete them too, which cannot be undone: sudo rm -rf $DATA $CONF && sudo userdel $ACCOUNT"
}

case "${1:-}" in
  install) install_it ;;
  connect) connect_it ;;
  status) status_it ;;
  new-code) new_code ;;
  uninstall) uninstall_it ;;
  *) sed -n '2,9p' "$SELF" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
exit 0
__PAYLOAD__
