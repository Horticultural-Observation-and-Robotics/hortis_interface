#!/usr/bin/env bash
# Installs HORTIS and runs it as a service that starts on boot. Safe to run again: the first run
# installs, later runs update (Python packages, the kiichigo library, the service) and restart HORTIS.
#
# Usage (on the Pi, from the hortis_interface folder):
#   sudo bash scripts/install.sh                   install / update, enable and start the service
#   sudo bash scripts/install.sh --with-broker     also install the Mosquitto MQTT broker on this Pi
#   sudo bash scripts/install.sh --with-cloud      also install the cloud sync packages (InfluxDB, S3)
#   sudo bash scripts/install.sh --no-service      only install the dependencies
#   sudo bash scripts/install.sh --port 5000       serve on another port (default: 80, or the port
#                                                  of the existing install)
#   sudo bash scripts/install.sh --user alice      run HORTIS as this user (default: who ran sudo)
#   sudo bash scripts/install.sh --uninstall       remove the service (and the broker settings this
#                                                  script wrote); keeps the code, venv, config and data
#
# The motion platform's Python library (kiichigo) lives in the kiichigoMotion repository, next to
# the firmware it talks to. hortis/plugins/motion/install.sh clones that repository into
# vendor/kiichigoMotion (git-ignored), checks out the version this HORTIS was tested with
# (hortis/plugins/motion/KIICHIGO_VERSION), and installs host/python from it:
#   --kiichigo-ref TAG|BRANCH|COMMIT   check out another version instead (e.g. main to follow development)
#   --kiichigo-repo URL                clone from another URL (default: https://github.com/mohas95/kiichigoMotion.git)
#   --kiichigo-src PATH                use a checkout you already have instead (it is not pulled)
#   --no-kiichigo                      skip it (the motion plugin then can't be enabled)
# Flash the firmware from the same version: the host library refuses a controller whose protocol
# version differs.
#
# What it does:
#   1. apt: python3-venv, git, curl (and mosquitto with --with-broker)
#   2. venv/ in this folder (created as the service user) + pip install -r requirements.txt
#   3. serial port access for the motion controller (the 'dialout' group)
#   4. plugin dependencies, with each plugin's install script (the one its Install / update button
#      in Settings > Plugins runs): python-kasa (kasa); kiichigo (motion), cloned from the
#      kiichigoMotion repository; the cloud libraries (cloud_sync) with --with-cloud
#   5. /etc/systemd/system/hortis.service for this folder, user and port (keeps Environment= lines
#      you added to an existing one), enabled and (re)started; disables an old chip_interface service
#   6. checks: the packages import, passwordless sudo (Wi-Fi and reboot from the web page need it),
#      and that the server answers
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
SERVICE=hortis.service
OLD_SERVICE=chip_interface.service
KIICHIGO_REPO_DEFAULT="https://github.com/mohas95/kiichigoMotion.git"
# overridable for testing only
UNIT_DIR="${HORTIS_UNIT_DIR:-/etc/systemd/system}"
MOSQ_CONF="${HORTIS_MOSQ_CONF:-/etc/mosquitto/conf.d/hortis.conf}"
START_TIMEOUT="${HORTIS_START_TIMEOUT:-60}"
SKIP_APT="${HORTIS_SKIP_APT:-0}"

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWarning: %s\033[0m\n' "$*"; }
die()  { printf '\033[31mError: %s\033[0m\n' "$*" >&2; exit 1; }

as_user() {     # run a command as the service user, in the repo folder
    if [ "$RUN_USER" = "$(id -un)" ]; then (cd "$REPO" && "$@"); else (cd "$REPO" && sudo -u "$RUN_USER" -H -- "$@"); fi
}

# ------------------------------------------------------------------ options
MODE=install; BROKER=0; CLOUD=0; WITH_SERVICE=1; PORT=""; RUN_USER="${SUDO_USER:-}"
KIICHIGO=1; KIICHIGO_REPO="$KIICHIGO_REPO_DEFAULT"; KIICHIGO_REF=""; KIICHIGO_SRC=""
while [ $# -gt 0 ]; do
    case "$1" in
        --with-broker)   BROKER=1 ;;
        --with-cloud)    CLOUD=1 ;;
        --no-service)    WITH_SERVICE=0 ;;
        --no-kiichigo)   KIICHIGO=0 ;;
        --uninstall)     MODE=uninstall ;;
        --port)          [ $# -ge 2 ] || die "--port needs a number"; PORT="$2"; shift ;;
        --user)          [ $# -ge 2 ] || die "--user needs a name"; RUN_USER="$2"; shift ;;
        --kiichigo-ref)  [ $# -ge 2 ] || die "--kiichigo-ref needs a tag, branch or commit"; KIICHIGO_REF="$2"; shift ;;
        --kiichigo-repo) [ $# -ge 2 ] || die "--kiichigo-repo needs a URL"; KIICHIGO_REPO="$2"; shift ;;
        --kiichigo-src)  [ $# -ge 2 ] || die "--kiichigo-src needs a folder"; KIICHIGO_SRC="$2"; shift ;;
        -h|--help)       sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) die "unknown option '$1' (see --help)" ;;
    esac
    shift
done

[ "$(id -u)" -eq 0 ] || die "run with sudo: sudo bash scripts/install.sh"
if [ -z "$PORT" ]; then           # keep the port of an existing install, else 80
    PORT="$(grep -oE '^Environment=HORTIS_PORT=[0-9]+' "$UNIT_DIR/$SERVICE" 2>/dev/null | head -n1 | cut -d= -f3 || true)"
    PORT="${PORT:-80}"
fi
[[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "invalid port '$PORT'"
[ -f "$REPO/hortis/app.py" ] && [ -f "$REPO/requirements.txt" ] || die "can't find hortis/app.py and requirements.txt in $REPO"

# ------------------------------------------------------------------ uninstall
if [ "$MODE" = uninstall ]; then
    say "Removing the HORTIS service"
    systemctl disable --now "$SERVICE" 2>/dev/null || true
    rm -f "$UNIT_DIR/$SERVICE"
    systemctl daemon-reload 2>/dev/null || true
    if [ -f "$MOSQ_CONF" ] && grep -q 'Written by HORTIS' "$MOSQ_CONF"; then
        rm -f "$MOSQ_CONF"
        systemctl restart mosquitto 2>/dev/null || true
        echo "Removed the broker settings ($MOSQ_CONF). Mosquitto itself is still installed: sudo apt remove mosquitto"
    fi
    echo "Kept: the code, venv/, vendor/, your config and data. Delete the folder to remove everything:"
    echo "  rm -rf $REPO"
    exit 0
fi

[ -n "$RUN_USER" ] && [ "$RUN_USER" != root ] \
    || die "which user should run HORTIS? Run the script with sudo from that user, or pass --user NAME"
id "$RUN_USER" >/dev/null 2>&1 || die "user '$RUN_USER' doesn't exist"
REPO_OWNER="$(stat -c %U "$REPO")"
[ "$REPO_OWNER" = "$RUN_USER" ] || warn "$REPO belongs to $REPO_OWNER, but HORTIS will run as $RUN_USER: it must be able to write config/, data/ and vendor/ there"

echo "HORTIS folder: $REPO"
echo "runs as:       $RUN_USER"
echo "port:          $PORT"

# ------------------------------------------------------------------ 1. system packages
if [ "$SKIP_APT" = 1 ]; then
    say "System packages: skipped (HORTIS_SKIP_APT=1)"
else
    say "Installing system packages (apt)"
    apt-get update
    apt-get install -y python3 python3-venv python3-pip git curl ca-certificates
    if [ "$BROKER" = 1 ]; then
        apt-get install -y mosquitto mosquitto-clients
    fi
fi

# ------------------------------------------------------------------ 2. python environment
say "Python environment (venv/)"
# python-kasa (Kasa plugin) and current releases of the other packages need 3.11: Raspberry Pi OS
# Bookworm or later. See docs/getting-started/platforms.md.
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || die "HORTIS needs Python 3.11 or newer; this system has $(python3 -V 2>&1). Use Raspberry Pi OS Bookworm (Debian 12) or later."
if [ ! -x "$REPO/venv/bin/python" ]; then
    as_user python3 -m venv venv
    echo "created venv/"
else
    echo "using the existing venv/"
fi
as_user venv/bin/pip install --upgrade pip
as_user venv/bin/pip install --upgrade -r requirements.txt
check="$(as_user venv/bin/python -c 'import flask, flask_socketio, paho.mqtt, serial, requests' 2>&1)" \
    || die "the Python packages don't import:"$'\n'"$check"
echo "OK: the core packages import"

# ------------------------------------------------------------------ 3. serial port access
say "Serial port access"
if id -nG "$RUN_USER" | tr ' ' '\n' | grep -qx dialout; then
    echo "$RUN_USER is in the 'dialout' group (USB serial: the motion controller)"
else
    usermod -aG dialout "$RUN_USER"
    echo "added $RUN_USER to the 'dialout' group (USB serial: the motion controller)"
fi

# ------------------------------------------------------------------ 4. plugin dependencies
# Each plugin's own install script (the same one its Install / update button runs). They do pip
# and git as $RUN_USER, never as root.
export HORTIS_DIR="$REPO" HORTIS_VENV="$REPO/venv" HORTIS_USER="$RUN_USER"
say "Plugin dependencies"
bash "$REPO/hortis/plugins/kasa/install.sh"
if [ "$KIICHIGO" = 1 ]; then
    kargs=(--repo "$KIICHIGO_REPO")
    [ -z "$KIICHIGO_REF" ] || kargs+=(--ref "$KIICHIGO_REF")
    [ -z "$KIICHIGO_SRC" ] || kargs+=(--src "$KIICHIGO_SRC")
    bash "$REPO/hortis/plugins/motion/install.sh" "${kargs[@]}"
else
    echo "kiichigo skipped (--no-kiichigo): install it later with the Motion platform's Install / update button"
fi
if [ "$CLOUD" = 1 ]; then
    bash "$REPO/hortis/plugins/cloud_sync/install.sh"
fi

# ------------------------------------------------------------------ MQTT broker (optional)
if [ "$BROKER" = 1 ]; then
    say "MQTT broker (Mosquitto)"
    mkdir -p "$(dirname "$MOSQ_CONF")"
    if [ -f "$MOSQ_CONF" ] && ! grep -q 'Written by HORTIS' "$MOSQ_CONF"; then
        warn "$MOSQ_CONF exists and wasn't written by this script: left as it is"
    else
        cat > "$MOSQ_CONF" <<EOF
# Written by HORTIS scripts/install.sh --with-broker.
# Listen on the network so the atmino / nutrino nodes can publish. Anonymous access is fine on a
# private network; otherwise set up users (mosquitto_passwd) and remove allow_anonymous.
listener 1883
allow_anonymous true
EOF
        systemctl enable mosquitto >/dev/null 2>&1 || true
        systemctl restart mosquitto && echo "Mosquitto listening on port 1883 ($MOSQ_CONF)" \
            || warn "Mosquitto didn't start. Look at: journalctl -u mosquitto -n 50"
    fi
    echo "In HORTIS: Settings > System > MQTT broker = 127.0.0.1. In each node's portal: this Pi's address."
fi

# ------------------------------------------------------------------ 5. service
if [ "$WITH_SERVICE" = 1 ]; then
    say "Service ($SERVICE)"
    # keep Environment= lines you added (HORTIS_DATA_DIR, HORTIS_CONFIG_DIR, ...)
    extra_env=""
    if [ -f "$UNIT_DIR/$SERVICE" ]; then
        extra_env="$(grep -E '^[[:space:]]*Environment=' "$UNIT_DIR/$SERVICE" | grep -vE 'PYTHONUNBUFFERED|HORTIS_PORT' || true)"
        [ -z "$extra_env" ] || echo "keeping your settings from the existing service file:"$'\n'"$extra_env"
    fi
    if systemctl is-enabled "$OLD_SERVICE" >/dev/null 2>&1; then
        echo "disabling the old $OLD_SERVICE (it would also use port 80 and drive the same plugs)"
        systemctl disable --now "$OLD_SERVICE" || true
    fi
    caps=""
    if [ "$PORT" -lt 1024 ]; then
        caps="# ports below 1024 without running as root
AmbientCapabilities=CAP_NET_BIND_SERVICE"
    fi
    mkdir -p "$UNIT_DIR"
    cat > "$UNIT_DIR/$SERVICE" <<EOF
# Written by scripts/install.sh: run it again to update this file (Environment= lines are kept).
[Unit]
Description=HORTIS platform interface
After=network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$REPO
Environment=PYTHONUNBUFFERED=1
Environment=HORTIS_PORT=$PORT
# Optional settings (see docs/getting-started/install.md "Where files go"), e.g.:
# Environment=HORTIS_DATA_DIR=/media/$RUN_USER/usbdrive/hortis_data
# Environment=HORTIS_CONFIG_DIR=/home/$RUN_USER/.config/hortis
${extra_env}
ExecStart=$REPO/venv/bin/python -m hortis
${caps}
SupplementaryGroups=dialout
Restart=always
# stop the plugins cleanly (motors, plugs) before systemd gives up
KillSignal=SIGTERM
TimeoutStopSec=20
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable "$SERVICE" >/dev/null
    if systemctl restart "$SERVICE"; then
        echo "enabled and (re)started"
    else
        warn "the service didn't start. Look at: journalctl -u $SERVICE -n 50"
    fi
fi

# ------------------------------------------------------------------ 6. checks
say "Checks"
if sudo -u "$RUN_USER" -n sudo -n true >/dev/null 2>&1; then
    echo "$RUN_USER can use sudo without a password: Wi-Fi setup and reboot work from the web page"
else
    warn "$RUN_USER needs a password for sudo, so Wi-Fi setup and reboot won't work from the web page (everything else does). On Raspberry Pi OS 6.2 or later, turn on passwordless sudo in 'sudo raspi-config' (or Control Centre > System); see 'Passwordless sudo' in the docs (https://horticultural-observation-and-robotics.github.io/hortis_interface/latest/getting-started/install/)."
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
HOST="$(hostname)"
URL_PORT=$([ "$PORT" = 80 ] && echo "" || echo ":$PORT")
if [ "$WITH_SERVICE" = 1 ]; then
    up=0
    for _ in $(seq 1 "$START_TIMEOUT"); do
        if curl -fsS -o /dev/null "http://127.0.0.1:$PORT/api/state" 2>/dev/null; then up=1; break; fi
        sleep 1
    done
    if [ "$up" = 1 ]; then
        echo "HORTIS is answering on port $PORT"
    else
        warn "HORTIS didn't answer within $START_TIMEOUT s. Look at: journalctl -u $SERVICE -n 50"
    fi
fi

say "Done"
if [ "$WITH_SERVICE" = 1 ]; then
    cat <<EOF
Open HORTIS:  http://${IP:-<pi-address>}$URL_PORT    (or http://$HOST.local$URL_PORT)

The service starts on boot. Useful commands:
  journalctl -u $SERVICE -f                     follow the log
  sudo systemctl restart $SERVICE               restart
  git fetch --tags && git checkout <vX.Y.Z> && sudo bash scripts/install.sh
                                                update HORTIS to a release (docs/getting-started/updating.md)

Coming from chip_interface?  venv/bin/python scripts/migrate_chip_config.py ~/repo/chip_interface/config
EOF
else
    cat <<EOF
Dependencies installed. Start HORTIS by hand:
  cd $REPO && venv/bin/python -m hortis --port $PORT
or run this script without --no-service to install the service.
EOF
fi
