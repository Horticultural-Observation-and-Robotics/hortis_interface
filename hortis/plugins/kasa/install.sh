#!/usr/bin/env bash
# Installs / updates / removes python-kasa, the library that talks to the Kasa and Tapo plugs.
# Run from Settings → Plugins (Install / update, Uninstall), or by hand from the HORTIS folder:
#   bash hortis/plugins/kasa/install.sh               install or update to the latest release
#   bash hortis/plugins/kasa/install.sh --uninstall   remove it
# Updating is worth it when TP-Link changes the plugs' firmware: new protocols land in python-kasa.
set -euo pipefail
# shellcheck source=../../../scripts/plugin_lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/plugin_lib.sh"
hortis_init "$@"

if [ "$UNINSTALL" = 1 ]; then
    pip_uninstall python-kasa
    echo; echo "Done. The Kasa plugin can't be enabled until it's installed again."
    exit 0
fi

before="$(pip_version python-kasa)"
pip_install "python-kasa>=0.10"
check_import kasa
after="$(pip_version python-kasa)"
if [ "$before" = "$after" ]; then
    echo; echo "Done: python-kasa $after (already the latest)"
else
    echo; echo "Done: python-kasa ${before:+$before -> }$after"
fi
