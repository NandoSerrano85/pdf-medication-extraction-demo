#!/usr/bin/env bash
# Put a backup made by scripts/backup.sh into the running stack. Everything
# now in the stack's database and file storage is replaced.
#
#   scripts/restore.sh BACKUP.mxb BACKUP_PRIVATE_KEY [DATA_KEY_FILE]
#
# BACKUP_PRIVATE_KEY is the file from `make stack-backup-key`, kept off the
# server. DATA_KEY_FILE is your copy of the data encryption key, needed only
# when the backup does not carry one (it carries one when a key service
# locked it). Without the right data key the restored data cannot be read.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ $# -lt 2 ]]; then
  sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi
BACKUP="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
PRIVATE_KEY="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
DATA_KEY="${3:-}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
umask 077

# Unlock in a throwaway container with no network. A backup that was cut
# short or altered stops here, before anything in the stack is touched.
docker run --rm -i --network none --read-only --cap-drop ALL \
  --user "$(id -u):$(id -g)" -v "$PRIVATE_KEY:/backup.key:ro" \
  medextract-app:local python -m medextract backup-open --key /backup.key \
  < "$BACKUP" > "$WORK/bundle.tar"
tar -C "$WORK" -xf "$WORK/bundle.tar"
rm "$WORK/bundle.tar"
echo "Backup opened: $(head -1 "$WORK/manifest.txt")"

if [[ -f "$WORK/data.key" ]]; then DATA_KEY="$WORK/data.key"; fi
if [[ -z "$DATA_KEY" ]]; then
  echo "error: this backup carries no data key. Pass your copy as the third argument." >&2
  exit 2
fi

docker compose stop app proxy >/dev/null
docker compose run --rm --no-deps -T secrets sh -c \
  'cat > /out/app/data.key.new && chown 10001:10001 /out/app/data.key.new && chmod 400 /out/app/data.key.new && mv -f /out/app/data.key.new /out/app/data.key' \
  < "$DATA_KEY"
docker compose exec -T db bash -c \
  'PGPASSWORD="$(cat /run/db/owner-password)" PGOPTIONS="-c statement_timeout=0" pg_restore --clean --if-exists --no-owner --single-transaction --username=medextract_owner --dbname=medextract' \
  < "$WORK/database.dump"
docker compose run --rm --no-deps -T app sh -c \
  'find /data -mindepth 1 -delete && tar -C /data -xf -' < "$WORK/files.tar"
docker compose up --detach --wait --wait-timeout 420 >/dev/null
docker compose exec -T app python -m medextract verify-log
echo "Restore finished."
