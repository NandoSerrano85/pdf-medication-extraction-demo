#!/usr/bin/env bash
# Start the database image on its own and run the database tests against it.
#
#   scripts/test_db.sh                 build docker/db and test it
#   DB_IMAGE=some-image scripts/test_db.sh   test an image that already exists
#
# Needs Docker, and root (or sudo) to hand the key files to the database's
# account. Everything it makes lives in a temp folder and is removed after.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Like grep -q, but it reads all of its input. grep -q stops at the first
# match, and with pipefail the command feeding it then counts as failed.
quiet_grep() { grep "$@" >/dev/null; }

IMAGE="${DB_IMAGE:-medextract-db:test}"
NAME="medextract-db-test-$$"
PORT="${DB_TEST_PORT:-55432}"
WORK="$(mktemp -d)"
SUDO=""
if [[ "$(id -u)" != "0" ]]; then SUDO="sudo"; fi

cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  $SUDO rm -rf "$WORK"
}
trap cleanup EXIT

if [[ -z "${DB_IMAGE:-}" ]]; then
  docker build -t "$IMAGE" docker/db
fi

# The same secrets the stack makes, with the app's share readable by us.
$SUDO env "PATH=$PATH" MEDEXTRACT_APP_UID="$(id -u)" \
  "$(command -v python)" -m medextract.bootstrap --out "$WORK/stack" >/dev/null

# shellcheck disable=SC2086
docker run -d --name "$NAME" \
  --user 999:999 --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --tmpfs /tmp --tmpfs /var/run/postgresql:uid=999,gid=999,mode=0750 \
  -v "$WORK/stack/db:/run/db:ro" \
  -p "127.0.0.1:$PORT:5432" \
  ${DB_RUN_ARGS:-} "$IMAGE" ${DB_COMMAND:-} >/dev/null

for _ in $(seq 1 60); do
  if docker exec "$NAME" pg_isready --quiet --dbname=medextract --username=medextract_app \
    && docker logs "$NAME" 2>&1 | quiet_grep "PostgreSQL init process complete"; then
    ready=1
    break
  fi
  sleep 1
done
if [[ -z "${ready:-}" ]]; then
  docker logs "$NAME" >&2
  echo "The database did not start." >&2
  exit 1
fi
sleep 2

# The certificate names the host "db". hostaddr says where that is today.
export MEDEXTRACT_TEST_DATABASE_URL="postgresql://medextract_app@db:$PORT/medextract?hostaddr=127.0.0.1&sslmode=verify-full&sslrootcert=$WORK/stack/app/ca.crt"
export MEDEXTRACT_TEST_DATABASE_PASSWORD_FILE="$WORK/stack/app/db-password"
export MEDEXTRACT_TEST_DATA_KEY_FILE="$WORK/stack/app/data.key"
export MEDEXTRACT_TEST_DB_CONTAINER="$NAME"

python -m pytest tests/test_database_store.py -p no:cacheprovider "$@"

if [[ -z "${DB_SKIP_PGAUDIT:-}" ]]; then
  docker exec "$NAME" bash -c 'PGPASSWORD="$(cat /run/db/owner-password)" psql -U medextract_owner -d medextract -Atc "SHOW shared_preload_libraries"' | quiet_grep pgaudit
  docker logs "$NAME" 2>&1 | quiet_grep "AUDIT: SESSION"
  echo "pgaudit is loaded and writing audit lines."
fi
# No value a test stored may appear in the database's own log.
if docker logs "$NAME" 2>&1 | grep -E "Lisinopril|Dose confirmed|Noor"; then
  echo "A stored value leaked into the database log." >&2
  exit 1
fi
echo "Database checks passed."
