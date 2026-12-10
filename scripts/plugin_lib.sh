# shellcheck shell=bash disable=SC2034
# Helpers for plugin install scripts. Source it at the top of a plugin's install.sh:
#
#   #!/usr/bin/env bash
#   set -euo pipefail
#   . "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/plugin_lib.sh"     # built-in plugin
#   # custom_plugins/<name>/install.sh:  . "$(dirname "${BASH_SOURCE[0]}")/../../scripts/plugin_lib.sh"
#   hortis_init "$@"
#
#   if [ "$UNINSTALL" = 1 ]; then pip_uninstall some-package; exit 0; fi
#   pip_install "some-package>=1.2"
#
# After hortis_init:
#   HORTIS_DIR    the hortis_interface folder
#   HORTIS_VENV   HORTIS's virtual environment (venv/ by default)
#   HORTIS_USER   the user that runs HORTIS (owns the venv)
#   UNINSTALL     1 if --uninstall was passed, else 0
#   ARGS          the other arguments, for the script to parse
#
# The page runs scripts as HORTIS_USER, or with sudo when the plugin sets install_needs_root.
# The same script can be run by hand, with or without sudo: pip and git always run as
# HORTIS_USER, so the venv never gets files owned by root.

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWarning: %s\033[0m\n' "$*"; }
die()  { printf '\033[31mError: %s\033[0m\n' "$*" >&2; exit 1; }

hortis_init() {
    export DEBIAN_FRONTEND=noninteractive PIP_DISABLE_PIP_VERSION_CHECK=1 GIT_TERMINAL_PROMPT=0
    local lib_dir
    lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    HORTIS_DIR="${HORTIS_DIR:-$(cd "$lib_dir/.." && pwd)}"
    HORTIS_VENV="${HORTIS_VENV:-$HORTIS_DIR/venv}"
    if [ -z "${HORTIS_USER:-}" ] || { [ "$(id -u)" -eq 0 ] && [ "$HORTIS_USER" = root ]; }; then
        # through sudo the variables are gone: the venv's owner is the user that runs HORTIS
        HORTIS_USER="$(stat -c %U "$HORTIS_VENV" 2>/dev/null || stat -c %U "$HORTIS_DIR")"
    fi
    export HORTIS_DIR HORTIS_VENV HORTIS_USER
    [ -x "$HORTIS_VENV/bin/python" ] || die "no Python environment at $HORTIS_VENV: run 'sudo bash scripts/install.sh' first"
    UNINSTALL=0
    ARGS=()
    for a in "$@"; do
        case "$a" in
            --uninstall) UNINSTALL=1 ;;
            *) ARGS+=("$a") ;;
        esac
    done
    echo "HORTIS: $HORTIS_DIR (venv $HORTIS_VENV, user $HORTIS_USER)"
}

# Run a command as HORTIS_USER, from HORTIS_DIR.
as_hortis_user() {
    if [ "$(id -un)" = "$HORTIS_USER" ]; then
        (cd "$HORTIS_DIR" && "$@")
    elif [ "$(id -u)" -eq 0 ]; then
        (cd "$HORTIS_DIR" && sudo -u "$HORTIS_USER" -H -- env DEBIAN_FRONTEND=noninteractive \
            PIP_DISABLE_PIP_VERSION_CHECK=1 GIT_TERMINAL_PROMPT=0 "$@")
    else
        die "this has to run as $HORTIS_USER (who owns $HORTIS_VENV), or with sudo"
    fi
}

# pip install --upgrade into HORTIS's venv. Arguments are passed to pip.
pip_install() {
    say "pip install $*"
    as_hortis_user "$HORTIS_VENV/bin/pip" install --upgrade "$@"
}

# pip uninstall -y; packages that aren't installed are skipped.
pip_uninstall() {
    local p
    for p in "$@"; do
        if as_hortis_user "$HORTIS_VENV/bin/pip" show -q "$p" >/dev/null 2>&1; then
            say "pip uninstall $p"
            as_hortis_user "$HORTIS_VENV/bin/pip" uninstall -y "$p"
        else
            echo "$p is not installed"
        fi
    done
}

# Print the installed version of a Python distribution (empty if not installed).
pip_version() {
    as_hortis_user "$HORTIS_VENV/bin/python" -c \
        "import importlib.metadata as m, sys
try: print(m.version(sys.argv[1]))
except m.PackageNotFoundError: pass" "$1" 2>/dev/null || true
}

# Check that a module imports in HORTIS's venv; fail with the error if not.
check_import() {
    local out
    out="$(as_hortis_user "$HORTIS_VENV/bin/python" -c "import $1" 2>&1)" || die "$1 doesn't import:"$'\n'"$out"
    echo "OK: $1 imports"
}

need_root() {
    [ "$(id -u)" -eq 0 ] || die "this step needs root: run with sudo (or set install_needs_root=True in the plugin)"
}

# apt-get install -y (needs root).
apt_install() {
    need_root
    say "apt install $*"
    apt-get update
    apt-get install -y "$@"
}
