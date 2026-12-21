#!/usr/bin/env bash
# Remove local backups older than the retention period.
#
#   scripts/backup_prune.sh BACKUP_DIR KEEP_DAYS [KEEP_AT_LEAST]
#
# A backup's age is read from the time in its file name
# (medextract-YYYYMMDDTHHMMSSZ.mxb), so copying or touching a file does not
# make it look new. The newest KEEP_AT_LEAST backups (default 3) are never
# removed, however old: if backups have been failing for longer than the
# retention period, the last good ones must not be thrown away.
# Prints the number of files removed.
set -euo pipefail
DIR="${1:?backup folder}"
DAYS="${2-}"
AT_LEAST="${3:-3}"
if ! [[ "$DAYS" =~ ^[0-9]+$ ]] || (( DAYS < 1 )); then
  echo "error: the retention period must be a whole number of days, 1 or more (got '$DAYS')." >&2
  exit 2
fi
if ! [[ "$AT_LEAST" =~ ^[0-9]+$ ]]; then
  echo "error: the number of backups always kept must be a whole number (got '$AT_LEAST')." >&2
  exit 2
fi
# GNU date first, then the BSD form (macOS).
cutoff="$(date -u -d "$DAYS days ago" +%Y%m%dT%H%M%SZ 2>/dev/null || date -u -v"-${DAYS}d" +%Y%m%dT%H%M%SZ)"

shopt -s nullglob
files=("$DIR"/medextract-*.mxb)
# The time in the name sorts as text, oldest first.
IFS=$'\n' sorted=($(printf '%s\n' "${files[@]}" | sort)); unset IFS
removable=$(( ${#sorted[@]} - AT_LEAST ))
removed=0
for (( i = 0; i < removable; i++ )); do
  name="$(basename "${sorted[$i]}")"
  stamp="${name#medextract-}"; stamp="${stamp%.mxb}"
  [[ "$stamp" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] || continue
  if [[ "$stamp" < "$cutoff" ]]; then
    rm -f -- "${sorted[$i]}"
    removed=$(( removed + 1 ))
  fi
done
echo "$removed"
