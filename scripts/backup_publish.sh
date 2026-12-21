#!/usr/bin/env bash
# Hand the backup records to the app, so the admin's screen can show whether
# backups ran and whether a restore test is due.
#
#   scripts/backup_publish.sh RECORD_DIR
#
# Copies backup-record.tsv and restore-tests.tsv from RECORD_DIR into the
# app's data folder. The backup and restore test scripts call this after
# every run, good or failed. If the app is not running nothing is copied and
# nothing fails: the records stay where they are and go over next time.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
DIR="${1:?the folder holding the record files}"

for name in backup-record.tsv restore-tests.tsv; do
  [[ -s "$DIR/$name" ]] || continue
  docker compose exec -T app sh -c \
    "mkdir -p /data/backup-records && cat > /data/backup-records/$name.new && mv -f /data/backup-records/$name.new /data/backup-records/$name" \
    < "$DIR/$name" >/dev/null 2>&1 || true
done
exit 0
