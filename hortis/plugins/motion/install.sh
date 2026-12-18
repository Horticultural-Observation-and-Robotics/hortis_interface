#!/usr/bin/env bash
# Installs / updates / removes kiichigo, the Python library that talks to the kiichigo motion
# controller. It isn't on PyPI: it lives in the kiichigoMotion repository (host/python), next to
# the firmware it talks to, so this script clones that repository into vendor/kiichigoMotion
# (git-ignored), checks out a version, and installs host/python into HORTIS's venv.
#
# The version: by default the one this HORTIS release was tested with, written in
# hortis/plugins/motion/KIICHIGO_VERSION (tag v<that>). --ref chooses another.
#
# Run from Settings → Plugins (Install / update, Uninstall), or by hand from the HORTIS folder:
#   bash hortis/plugins/motion/install.sh                     install the tested version
#   bash hortis/plugins/motion/install.sh --ref v2.1.0        another tag, branch or commit
#   bash hortis/plugins/motion/install.sh --ref main          follow kiichigo's development
#   bash hortis/plugins/motion/install.sh --repo URL          clone from a fork or an SSH URL
#   bash hortis/plugins/motion/install.sh --src PATH          use your own checkout (not pulled)
#   bash hortis/plugins/motion/install.sh --uninstall         remove the package (keeps vendor/)
# scripts/install.sh runs this too (its --kiichigo-* options are passed here).
#
# Flash the firmware from the same version (the .uf2 files of that kiichigoMotion release): the
# library refuses a controller whose protocol version differs. A tag or commit stays fixed; a
# branch is followed (pulled on every run).
set -euo pipefail
# shellcheck source=../../../scripts/plugin_lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/plugin_lib.sh"
hortis_init "$@"

REPO_URL_DEFAULT="https://github.com/mohas95/kiichigoMotion.git"
git_h() { as_hortis_user env GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new" git "$@"; }

if [ "$UNINSTALL" = 1 ]; then
    pip_uninstall kiichigo
    echo; echo "Done. Kept the checkout in vendor/kiichigoMotion (delete it yourself if you want)."
    exit 0
fi

TESTED="$(tr -d '[:space:]' < "$(dirname "${BASH_SOURCE[0]}")/KIICHIGO_VERSION")"
REPO_URL="$REPO_URL_DEFAULT"; REF="v$TESTED"; SRC=""
set -- "${ARGS[@]+"${ARGS[@]}"}"
while [ $# -gt 0 ]; do
    case "$1" in
        --ref)  [ $# -ge 2 ] || die "--ref needs a tag, branch or commit"; REF="$2"; shift ;;
        --repo) [ $# -ge 2 ] || die "--repo needs a URL"; REPO_URL="$2"; shift ;;
        --src)  [ $# -ge 2 ] || die "--src needs a folder"; SRC="$2"; shift ;;
        *) die "unknown option '$1'" ;;
    esac
    shift
done

say "kiichigo motion library"
if [ -n "$SRC" ]; then
    SRC="$(cd "$SRC" 2>/dev/null && pwd)" || die "--src: no folder '$SRC'"
    echo "using your checkout $SRC (not pulled: update it yourself)"
else
    SRC="$HORTIS_DIR/vendor/kiichigoMotion"
    OLD="$HORTIS_DIR/vendor/kiichigoFirmware"   # made before the repository was renamed
    if [ ! -e "$SRC" ] && [ -d "$OLD/.git" ]; then
        echo "moving vendor/kiichigoFirmware to vendor/kiichigoMotion (the repository was renamed)"
        as_hortis_user mv "$OLD" "$SRC"
    fi
    if [ -d "$SRC/.git" ]; then
        echo "updating vendor/kiichigoMotion"
        git_h -C "$SRC" remote set-url origin "$REPO_URL"
        git_h -C "$SRC" fetch --tags --prune origin \
            || die "can't fetch $REPO_URL. Check the network, or use --src with a local checkout"
    else
        echo "cloning $REPO_URL into vendor/kiichigoMotion"
        as_hortis_user mkdir -p "$HORTIS_DIR/vendor"
        git_h clone "$REPO_URL" "$SRC" || die "can't clone $REPO_URL.
  If the repository is private, give $HORTIS_USER an SSH deploy key and use
  --repo git@github.com:mohas95/kiichigoMotion.git, or use --src with a checkout you copied here."
    fi
    if [ -n "$REF" ]; then
        if git_h -C "$SRC" show-ref --verify --quiet "refs/remotes/origin/$REF"; then
            git_h -C "$SRC" checkout -B "$REF" "origin/$REF"
        else
            git_h -C "$SRC" checkout --detach "$REF" || die "no tag, branch or commit '$REF' in $REPO_URL"
        fi
    else
        branch="$(git_h -C "$SRC" symbolic-ref --short -q HEAD || true)"
        if [ -n "$branch" ]; then
            git_h -C "$SRC" merge --ff-only "origin/$branch" \
                || warn "vendor/kiichigoMotion has local changes or diverged; left as it is"
        else
            echo "on a fixed version (detached HEAD): use --ref to change it"
        fi
    fi
fi
[ -f "$SRC/host/python/pyproject.toml" ] || die "$SRC has no host/python/pyproject.toml.
  Either it isn't the kiichigoMotion repository, or this version predates the Python host library
  (e.g. v1.0.0): use a newer --ref, such as main."

# --force-reinstall: the package version rarely changes, the code does. pyserial comes with HORTIS.
pip_install --force-reinstall --no-deps "$SRC/host/python"
pv="$(as_hortis_user "$HORTIS_VENV/bin/python" -c 'from kiichigo import protocol; print(protocol.PROTOCOL_VERSION)' 2>&1)" \
    || die "kiichigo doesn't import:"$'\n'"$pv"
desc="$(git_h -C "$SRC" describe --tags --always 2>/dev/null || echo 'unknown version')"

if ! id -nG "$HORTIS_USER" | tr ' ' '\n' | grep -qx dialout; then
    warn "$HORTIS_USER isn't in the 'dialout' group, so it can't open the controller's serial port. Fix: sudo usermod -aG dialout $HORTIS_USER (or run 'sudo bash scripts/install.sh'), then restart HORTIS"
fi
echo; echo "Done: kiichigo from $desc (protocol version $pv). Flash the firmware from the same version."
if [ "$REF" != "v$TESTED" ]; then
    echo "Note: this HORTIS was tested with kiichigo $TESTED (tag v$TESTED); you chose '$REF'."
fi
