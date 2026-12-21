#!/usr/bin/env bash
# Prove that a backup can be opened and read, without touching the running
# stack, and write down that the test was done.
#
#   scripts/restore_test.sh BACKUP.mxb BACKUP_PRIVATE_KEY
#
# The backup is unlocked in a throwaway container with no network. A backup
# that was cut short or altered does not open. Then its parts are checked:
# the note saying when it was made, the database copy (read by the
# database's own restore tool, which lists every table in it), and the
# stored files. Nothing is written into the stack.
#
# Each test, passed or failed, adds a line to restore-tests.tsv beside the
# backup: when, who, which backup, its SHA-256, what was found, the result.
# Keep that file: it is the evidence that restores are tested.
#
# This checks that a backup is whole and readable. It does not start the app
# on the restored data. scripts/restore.sh does that, CI does it on every
# push, and a full drill on a spare machine once a year is still worth doing.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ $# -lt 2 ]]; then
  sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi
BACKUP="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
PRIVATE_KEY="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
RECORD="${RESTORE_TEST_RECORD:-$(dirname "$BACKUP")/restore-tests.tsv}"
WHEN="$(date -u +%Y%m%dT%H%M%SZ)"
WHO="${RESTORE_TEST_BY:-${USER:-unknown}}"
WORK="$(mktemp -d)"
umask 077
sum="$( (sha256sum "$BACKUP" 2>/dev/null || shasum -a 256 "$BACKUP") | cut -d' ' -f1)"
found="-"
STEP="opening the backup"

finish() {
  local code=$?
  rm -rf -- "${WORK:?}"
  [[ -s "$RECORD" ]] || printf 'when\tby\tbackup\tsha256\tfound\tresult\n' > "$RECORD"
  local result="passed"
  if (( code != 0 )); then result="FAILED while $STEP"; fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$WHEN" "$WHO" "$(basename "$BACKUP")" "$sum" "$found" "$result" >> "$RECORD"
  bash "$ROOT/scripts/backup_publish.sh" "$(dirname "$RECORD")"
  if (( code == 0 )); then
    echo "Restore test passed. Recorded in $RECORD"
  else
    echo "Restore test FAILED while $STEP. Recorded in $RECORD" >&2
  fi
  exit "$code"
}
trap finish EXIT

docker run --rm -i --network none --read-only --cap-drop ALL \
  --user "$(id -u):$(id -g)" -v "$PRIVATE_KEY:/backup.key:ro" \
  medextract-app:local python -m medextract backup-open --key /backup.key \
  < "$BACKUP" > "$WORK/bundle.tar"
tar -C "$WORK" -xf "$WORK/bundle.tar"
rm -f -- "${WORK:?}/bundle.tar"

STEP="reading the note of when it was made"
made="$(sed -n 's/^made //p' "$WORK/manifest.txt")"
[[ "$made" =~ ^[0-9]{8}T[0-9]{6}Z$ ]]
echo "Backup opened: made $made"

STEP="reading the database copy"
[[ -s "$WORK/database.dump" ]]
tables="$(docker run --rm -i --network none --read-only --cap-drop ALL --user "$(id -u):$(id -g)" \
  --entrypoint pg_restore medextract-db:local --list < "$WORK/database.dump" | grep -c ' TABLE DATA ' || true)"
(( tables > 0 ))
echo "Database copy: readable, $tables tables with data"

STEP="reading the stored files"
files="$(tar -tf "$WORK/files.tar" | grep -c -v '/$' || true)"
echo "Stored files: readable, $files files"
key="no data key inside, your own copy is needed"
if [[ -f "$WORK/data.key" ]]; then key="data key included, locked"; fi
echo "Data encryption key: $key"
found="made $made; $tables tables; $files files; $key"
