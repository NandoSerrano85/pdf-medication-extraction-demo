#!/usr/bin/env bash
# Make one locked backup of the running stack: the database and every stored
# document, recording and extraction file.
#
#   scripts/backup.sh
#
# Settings (all optional), so no host is assumed:
#   BACKUP_DIR             where the backup file is written (default ./backups)
#   BACKUP_UPLOAD_COMMAND  a command run with the backup file's path added as
#                          its last argument, to copy it off this machine.
#                          Any host's tool fits, usually as a two-line script
#                          of your own, for example one that runs
#                          `aws s3 cp "$1" s3://my-bucket/` or `rclone copy`.
#                          The file is already locked, so the storage it goes
#                          to never sees readable data.
#                          scripts/backup_copy.sh is one such command: it
#                          copies to a second volume (BACKUP_COPY_DIR) and
#                          keeps that volume to its own retention period.
#   BACKUP_KEEP_DAYS       remove local backups older than this many days
#                          (default 30). This is the retention period. It
#                          covers the copies in BACKUP_DIR only: set the same
#                          period as a lifecycle rule on the storage that
#                          BACKUP_UPLOAD_COMMAND copies to.
#   BACKUP_KEEP_AT_LEAST   the newest backups that are never removed, however
#                          old (default 3)
#   BACKUP_ALERT_COMMAND   a command run with one sentence as its last
#                          argument when a backup fails, for example a script
#                          of yours that sends mail or posts to a pager
#
# Every run, good or failed, adds one line to BACKUP_DIR/backup-record.tsv:
# when, result, file, size, SHA-256, whether it was copied off the machine,
# how many old backups were removed. That file is the evidence that backups
# ran on schedule. scripts/backup_schedule.sh runs this script every day.
#
# The backup is locked with the stack's backup public key. Opening it takes
# the private key, which belongs off this machine (make stack-backup-key).
# The data encryption key is included only when a key service has locked it;
# a key stored as it is never travels with the data it protects.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

BACKUP_DIR="${BACKUP_DIR:-$ROOT/backups}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-30}"
KEEP_AT_LEAST="${BACKUP_KEEP_AT_LEAST:-3}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TARGET="$BACKUP_DIR/medextract-$STAMP.mxb"
RECORD="$BACKUP_DIR/backup-record.tsv"
WORK="$(mktemp -d)"
umask 077
mkdir -p "$BACKUP_DIR"
if ! [[ "$KEEP_DAYS" =~ ^[0-9]+$ ]] || (( KEEP_DAYS < 1 )); then
  echo "error: BACKUP_KEEP_DAYS must be a whole number of days, 1 or more (got '$KEEP_DAYS')." >&2
  exit 2
fi

record() {
  # when, result, file, bytes, sha256, copied off, old backups removed, note
  [[ -s "$RECORD" ]] || printf 'when\tresult\tfile\tbytes\tsha256\tcopied_off\tremoved\tnote\n' > "$RECORD"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$STAMP" "$@" >> "$RECORD"
  # The admin's screen reads the record from inside the app.
  bash "$ROOT/scripts/backup_publish.sh" "$BACKUP_DIR"
}
STEP="starting"
finish() {
  local code=$?
  rm -rf -- "${WORK:?}" "${TARGET:?}.partial"
  if (( code != 0 )); then
    record failed "-" "-" "-" "-" "-" "stopped while $STEP"
    echo "Backup FAILED while $STEP." >&2
    if [[ -n "${BACKUP_ALERT_COMMAND:-}" ]]; then
      # shellcheck disable=SC2086
      $BACKUP_ALERT_COMMAND "MedExtract backup failed at $STAMP while $STEP." || true
    fi
  fi
  exit "$code"
}
trap finish EXIT

# One backup at a time. A run that starts while another is going stops here.
if command -v flock >/dev/null 2>&1; then
  exec 9> "$BACKUP_DIR/.backup.lock"
  STEP="waiting for another backup to finish"
  flock -n 9 || { echo "Another backup is running." >&2; exit 75; }
fi

# Everything gathered here is already ciphertext: the database holds only
# sealed values and the files are sealed on disk.
STEP="copying the database"
docker compose exec -T db bash -c \
  'PGPASSWORD="$(cat /run/db/owner-password)" PGOPTIONS="-c statement_timeout=0" pg_dump --format=custom --username=medextract_owner medextract' \
  > "$WORK/database.dump"
STEP="copying the stored files"
docker compose exec -T app tar -C /data -cf - . > "$WORK/files.tar"
if docker compose exec -T app python -m medextract key export-locked > "$WORK/data.key" 2>/dev/null; then
  key_note="included, locked by the key service"
else
  rm -f "$WORK/data.key"
  key_note="NOT included: it is not locked by a key service, so keep your own copy of it somewhere safe"
fi
printf 'made %s\nformat 1\n' "$STAMP" > "$WORK/manifest.txt"

STEP="locking the backup"
tar -C "$WORK" -cf - . \
  | docker compose exec -T app python -m medextract backup-seal --to /run/medextract/backup.pub \
  > "$TARGET.partial"
mv "$TARGET.partial" "$TARGET"
echo "Backup written: $TARGET ($(du -h "$TARGET" | cut -f1))"
echo "Data encryption key: $key_note."

bytes="$(wc -c < "$TARGET" | tr -d ' ')"
sum="$( (sha256sum "$TARGET" 2>/dev/null || shasum -a 256 "$TARGET") | cut -d' ' -f1)"

copied="no"
if [[ -n "${BACKUP_UPLOAD_COMMAND:-}" ]]; then
  STEP="copying the backup off this machine"
  # shellcheck disable=SC2086
  $BACKUP_UPLOAD_COMMAND "$TARGET"
  copied="yes"
  echo "Copied off this machine with: $BACKUP_UPLOAD_COMMAND"
fi
STEP="removing backups past the retention period"
removed="$(bash "$ROOT/scripts/backup_prune.sh" "$BACKUP_DIR" "$KEEP_DAYS" "$KEEP_AT_LEAST")"
record ok "$(basename "$TARGET")" "$bytes" "$sum" "$copied" "$removed" "kept $KEEP_DAYS days"
# The second volume gets the record with this run's line in it.
if [[ -n "${BACKUP_COPY_DIR:-}" && -d "$BACKUP_COPY_DIR" && -w "$BACKUP_COPY_DIR" ]]; then
  cp -- "$RECORD" "$BACKUP_COPY_DIR/backup-record.tsv" || true
fi
echo "Removed $removed backups older than $KEEP_DAYS days. Record: $RECORD"
