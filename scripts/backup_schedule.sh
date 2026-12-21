#!/usr/bin/env bash
# Run scripts/backup.sh every day, with the scheduler this machine already
# has: a systemd timer where there is systemd, a cron line otherwise.
#
#   scripts/backup_schedule.sh install [--at HH:MM] [--print]
#   scripts/backup_schedule.sh status
#   scripts/backup_schedule.sh remove
#
# install   sets up one backup a day at HH:MM, this machine's time (default
#           02:30). With systemd, a backup missed while the machine was off
#           runs at the next start. --print shows what would be installed
#           and changes nothing.
# status    says whether the schedule is installed, when the last backup
#           was made and how it went. It exits 1 when the newest good backup
#           is older than BACKUP_MAX_AGE_HOURS (default 36), so it can be
#           used as a monitoring check.
# remove    takes the schedule out again. Backups already made stay.
#
# Settings for the daily run go in backup.env beside docker-compose.yml, one
# NAME=value per line (see backup.env.example): BACKUP_DIR, BACKUP_KEEP_DAYS,
# BACKUP_KEEP_AT_LEAST, BACKUP_UPLOAD_COMMAND, BACKUP_ALERT_COMMAND.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME="medextract-backup"
MARK="# $NAME"

usage() { sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
action="${1:-}"; shift || true
AT="02:30"; PRINT=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --at) AT="${2:-}"; shift 2 || usage ;;
    --print) PRINT=1; shift ;;
    *) usage ;;
  esac
done
if ! [[ "$AT" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]]; then
  echo "error: --at takes a time as HH:MM, for example 02:30 (got '$AT')." >&2
  exit 2
fi
HOUR="${AT%:*}"; MINUTE="${AT#*:}"

has_systemd() { [[ -d /run/systemd/system ]] && command -v systemctl >/dev/null 2>&1; }
if [[ "$(id -u)" == "0" ]]; then
  UNIT_DIR="/etc/systemd/system"; SYSTEMCTL=(systemctl)
else
  UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"; SYSTEMCTL=(systemctl --user)
fi
# For tests: write the units somewhere else and do not call systemctl.
if [[ -n "${BACKUP_SCHEDULE_UNIT_DIR:-}" ]]; then
  UNIT_DIR="$BACKUP_SCHEDULE_UNIT_DIR"; SYSTEMCTL=(true)
  has_systemd() { true; }
fi

service_unit() {
  cat <<UNIT
[Unit]
Description=MedExtract daily backup
After=docker.service

[Service]
Type=oneshot
WorkingDirectory=$ROOT
EnvironmentFile=-$ROOT/backup.env
ExecStart=/usr/bin/env bash $ROOT/scripts/backup.sh
UNIT
}
timer_unit() {
  cat <<UNIT
[Unit]
Description=MedExtract daily backup at $AT

[Timer]
OnCalendar=*-*-* $AT:00
Persistent=true

[Install]
WantedBy=timers.target
UNIT
}
cron_line() {
  # backup.env is read the same way systemd reads it: NAME=value lines.
  printf '%s %s * * * cd %q && { set -a; [ -f backup.env ] && . ./backup.env; set +a; bash scripts/backup.sh; } >> %q 2>&1 %s\n' \
    "$((10#$MINUTE))" "$((10#$HOUR))" "$ROOT" "$ROOT/backups/backup-output.log" "$MARK"
}

backup_dir() {
  local dir=""
  if [[ -f "$ROOT/backup.env" ]]; then
    dir="$(sed -n 's/^BACKUP_DIR=//p' "$ROOT/backup.env" | tail -1 | tr -d "\"'")"
  fi
  echo "${BACKUP_DIR:-${dir:-$ROOT/backups}}"
}

case "$action" in
  install)
    if has_systemd; then
      if (( PRINT )); then
        echo "## $UNIT_DIR/$NAME.service"; service_unit
        echo; echo "## $UNIT_DIR/$NAME.timer"; timer_unit
        exit 0
      fi
      mkdir -p "$UNIT_DIR"
      service_unit > "$UNIT_DIR/$NAME.service"
      timer_unit > "$UNIT_DIR/$NAME.timer"
      "${SYSTEMCTL[@]}" daemon-reload
      "${SYSTEMCTL[@]}" enable --now "$NAME.timer"
      echo "Installed: a backup every day at $AT (systemd timer $NAME.timer)."
      if [[ "$(id -u)" != "0" ]]; then
        echo "This is your own timer. For it to run while you are signed out: loginctl enable-linger ${USER:-you}"
      fi
    else
      if (( PRINT )); then echo "## crontab line"; cron_line; exit 0; fi
      command -v crontab >/dev/null 2>&1 || {
        echo "error: this machine has neither systemd nor cron. Run scripts/backup.sh from its own scheduler." >&2
        exit 1
      }
      mkdir -p "$ROOT/backups"
      { crontab -l 2>/dev/null | grep -v -F "$MARK" || true; cron_line; } | crontab -
      echo "Installed: a backup every day at $AT (cron)."
    fi
    echo "Settings are read from $ROOT/backup.env. Check with: scripts/backup_schedule.sh status"
    ;;
  remove)
    if has_systemd && [[ -f "$UNIT_DIR/$NAME.timer" ]]; then
      "${SYSTEMCTL[@]}" disable --now "$NAME.timer" || true
      rm -f -- "${UNIT_DIR:?}/${NAME:?}.timer" "${UNIT_DIR:?}/${NAME:?}.service"
      "${SYSTEMCTL[@]}" daemon-reload
    fi
    if command -v crontab >/dev/null 2>&1 && crontab -l 2>/dev/null | grep -q -F "$MARK"; then
      crontab -l | grep -v -F "$MARK" | crontab -
    fi
    echo "The daily backup is no longer scheduled. Backups already made are untouched."
    ;;
  status)
    if has_systemd && [[ -f "$UNIT_DIR/$NAME.timer" ]]; then
      echo "Schedule: $(sed -n 's/^Description=//p' "$UNIT_DIR/$NAME.timer") (systemd)"
    elif command -v crontab >/dev/null 2>&1 && crontab -l 2>/dev/null | grep -q -F "$MARK"; then
      echo "Schedule: daily at $(crontab -l | grep -F "$MARK" | awk '{printf "%02d:%02d", $2, $1}') (cron)"
    else
      echo "Schedule: NOT installed. Run: scripts/backup_schedule.sh install"
    fi
    DIR="$(backup_dir)"
    RECORD="$DIR/backup-record.tsv"
    MAX_AGE="${BACKUP_MAX_AGE_HOURS:-36}"
    if [[ ! -s "$RECORD" ]]; then
      echo "Backups: none recorded in $DIR."
      exit 1
    fi
    last="$(tail -n 1 "$RECORD")"
    last_result="$(cut -f2 <<<"$last")"
    if [[ "$last_result" == "failed" ]]; then
      echo "Last run: $(cut -f1 <<<"$last"), FAILED ($(cut -f8 <<<"$last"))"
    else
      echo "Last run: $(cut -f1 <<<"$last"), $last_result"
    fi
    good="$(awk -F'\t' '$2 == "ok" { line = $0 } END { print line }' "$RECORD")"
    if [[ -z "$good" ]]; then
      echo "Last good backup: none."
      exit 1
    fi
    stamp="$(cut -f1 <<<"$good")"
    iso="${stamp:0:4}-${stamp:4:2}-${stamp:6:2}T${stamp:9:2}:${stamp:11:2}:${stamp:13:2}Z"
    then_s="$(date -u -d "$iso" +%s 2>/dev/null || date -u -j -f '%Y-%m-%dT%H:%M:%SZ' "$iso" +%s)"
    age_h=$(( ( $(date -u +%s) - then_s ) / 3600 ))
    echo "Last good backup: $stamp, $age_h hours ago, $(cut -f3 <<<"$good"), copied off this machine: $(cut -f6 <<<"$good")"
    echo "Backups kept here: $(find "$DIR" -name 'medextract-*.mxb' | wc -l | tr -d ' ')"
    if (( age_h > MAX_AGE )); then
      echo "WARNING: the newest good backup is older than $MAX_AGE hours."
      exit 1
    fi
    ;;
  *) usage ;;
esac
