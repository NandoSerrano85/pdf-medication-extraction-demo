#!/usr/bin/env bash
# Copy one backup to a second volume, and keep that volume to its own
# retention period. Made to be used as the backup's upload command:
#
#   BACKUP_UPLOAD_COMMAND=scripts/backup_copy.sh
#   BACKUP_COPY_DIR=/mnt/backup-volume/medextract
#
#   scripts/backup_copy.sh BACKUP.mxb
#
# Settings:
#   BACKUP_COPY_DIR         the folder on the second volume (required)
#   BACKUP_COPY_KEEP_DAYS   remove copies older than this many days. Default:
#                           BACKUP_KEEP_DAYS, or 30. This is the second
#                           volume's own delete rule.
#   BACKUP_COPY_SAME_DISK_OK=1  allow a folder on the same disk as the
#                           backup. Only for trying things out: a copy on
#                           the same disk is lost with it.
#
# The copy is checked against the original's SHA-256 before it counts. The
# two record files are copied too, so the evidence survives the first disk.
#
# The volume should be encrypted by the host (LUKS, or the cloud's encrypted
# disks). A backup is already locked before it gets here, so the volume's
# encryption is a second layer. This script says whether it can see one. It
# cannot check a cloud disk's encryption, which is set outside the machine.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

SOURCE="${1:?the backup file to copy}"
DEST="${BACKUP_COPY_DIR:-}"
KEEP_DAYS="${BACKUP_COPY_KEEP_DAYS:-${BACKUP_KEEP_DAYS:-30}}"
KEEP_AT_LEAST="${BACKUP_KEEP_AT_LEAST:-3}"
umask 077

if [[ -z "$DEST" ]]; then
  echo "error: set BACKUP_COPY_DIR to a folder on the second volume." >&2
  exit 2
fi
if [[ ! -d "$DEST" || ! -w "$DEST" ]]; then
  echo "error: $DEST is not a folder this account can write to. Is the volume mounted?" >&2
  exit 1
fi
if ! [[ "$KEEP_DAYS" =~ ^[0-9]+$ ]] || (( KEEP_DAYS < 1 )); then
  echo "error: BACKUP_COPY_KEEP_DAYS must be a whole number of days, 1 or more (got '$KEEP_DAYS')." >&2
  exit 2
fi

disk_of() { df -P "$1" | awk 'NR == 2 { print $1 }'; }
if [[ "$(disk_of "$DEST")" == "$(disk_of "$(dirname "$SOURCE")")" && "${BACKUP_COPY_SAME_DISK_OK:-}" != "1" ]]; then
  echo "error: $DEST is on the same disk as the backup. A copy there is lost with the disk." >&2
  echo "       Mount the second volume, or set BACKUP_COPY_SAME_DISK_OK=1 to try things out." >&2
  exit 1
fi

sha() { (sha256sum "$1" 2>/dev/null || shasum -a 256 "$1") | cut -d' ' -f1; }
name="$(basename "$SOURCE")"
cp -- "$SOURCE" "${DEST:?}/$name.partial"
if [[ "$(sha "$SOURCE")" != "$(sha "$DEST/$name.partial")" ]]; then
  rm -f -- "${DEST:?}/${name:?}.partial"
  echo "error: the copy on $DEST does not match the backup. It was removed." >&2
  exit 1
fi
mv -f -- "$DEST/$name.partial" "$DEST/$name"

# The records of runs and restore tests go with the backups.
for record in backup-record.tsv restore-tests.tsv; do
  if [[ -s "$(dirname "$SOURCE")/$record" ]]; then
    cp -- "$(dirname "$SOURCE")/$record" "$DEST/$record"
  fi
done

removed="$(bash "$ROOT/scripts/backup_prune.sh" "$DEST" "$KEEP_DAYS" "$KEEP_AT_LEAST")"

encrypted="could not tell from here"
if command -v findmnt >/dev/null 2>&1 && command -v lsblk >/dev/null 2>&1; then
  device="$(findmnt -n -o SOURCE --target "$DEST" 2>/dev/null || true)"
  if [[ -n "$device" ]] && lsblk -n -s -o TYPE "$device" 2>/dev/null | grep -q '^crypt$'; then
    encrypted="yes (the volume is an encrypted device)"
  fi
fi
echo "Copied to $DEST/$name and checked. Removed $removed copies older than $KEEP_DAYS days. Volume encrypted: $encrypted."
