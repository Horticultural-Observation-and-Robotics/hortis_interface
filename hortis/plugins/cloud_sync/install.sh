#!/usr/bin/env bash
# Installs / updates / removes the cloud sync libraries:
#   influxdb3-python   InfluxDB 3 client (readings and switch events)
#   boto3              Amazon S3 client (images and database backups)
# Run from Settings → Plugins, or by hand from the HORTIS folder:
#   bash hortis/plugins/cloud_sync/install.sh                       both
#   bash hortis/plugins/cloud_sync/install.sh --influxdb-only       only InfluxDB
#   bash hortis/plugins/cloud_sync/install.sh --s3-only             only S3
#   bash hortis/plugins/cloud_sync/install.sh --uninstall           remove both
set -euo pipefail
# shellcheck source=../../../scripts/plugin_lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/../../../scripts/plugin_lib.sh"
hortis_init "$@"

if [ "$UNINSTALL" = 1 ]; then
    pip_uninstall influxdb3-python boto3
    echo; echo "Done. Cloud sync can't send anything until they're installed again."
    exit 0
fi

want_influx=1; want_s3=1
for a in "${ARGS[@]}"; do
    case "$a" in
        --influxdb-only) want_s3=0 ;;
        --s3-only) want_influx=0 ;;
        *) die "unknown option '$a'" ;;
    esac
done
if [ "$want_influx" = 1 ]; then
    pip_install "influxdb3-python>=0.10"
    check_import influxdb_client_3
fi
if [ "$want_s3" = 1 ]; then
    pip_install "boto3>=1.34"
    check_import boto3
fi
echo; echo "Done: influxdb3-python $(pip_version influxdb3-python), boto3 $(pip_version boto3)"
