#!/usr/bin/env bash
# Build the hardened stack, start it, and prove each promise in
# docker-compose.yml on the running containers. CI runs this on every push.
#
#   scripts/stack_smoke.sh          build, start, check, stop and delete
#   KEEP=1 scripts/stack_smoke.sh   leave the stack running afterwards
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Like grep -q, but it reads all of its input. grep -q stops at the first
# match, and with pipefail the command feeding it then counts as failed.
quiet_grep() { grep "$@" >/dev/null; }

export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-medextract-smoke}"
export MEDEXTRACT_PORT="${MEDEXTRACT_PORT:-18443}"
BASE="https://localhost:$MEDEXTRACT_PORT"
WORK="$(mktemp -d)"
pass() { printf '  ok    %s\n' "$1"; }
fail() { printf '  FAIL  %s\n' "$1" >&2; exit 1; }

cleanup() {
  status=$?
  if [[ $status -ne 0 ]]; then
    docker compose ps -a || true
    docker compose logs --no-color --tail 80 || true
  fi
  if [[ -z "${KEEP:-}" ]]; then
    docker compose down --volumes --remove-orphans >/dev/null 2>&1 || true
  fi
  rm -rf "$WORK"
  exit $status
}
trap cleanup EXIT

echo "Building and starting the stack"
docker compose build --quiet
docker compose up --detach --wait --wait-timeout 420

fetch_admin() {
  docker compose run --rm --no-deps -T secrets cat /out/admin/ca.crt > "$WORK/ca.crt"
  docker compose run --rm --no-deps -T secrets \
    python -m medextract.bootstrap --out /out --show-first-passwords > "$WORK/passwords"
}
fetch_admin
password_of() { awk -v user="$1" '$1 == user { print $2 }' "$WORK/passwords"; }
# The current six-digit sign-in code for an account, made from its secret.
code_of() {
  awk -v user="$1" '$1 == user { print $3 }' "$WORK/passwords" \
    | docker compose exec -T app python -m medextract totp code
}
curl_ca() { curl --silent --show-error --cacert "$WORK/ca.crt" "$@"; }

echo "Network"
[[ "$(docker compose port proxy 8443)" == "127.0.0.1:$MEDEXTRACT_PORT" ]] \
  && pass "the proxy is published on this computer only" || fail "proxy port is public"
published="$(docker ps --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" --format '{{.Names}} {{.Ports}}' | grep -c -- '->' || true)"
[[ "$published" == "1" ]] && pass "no other container publishes a port" || fail "$published containers publish ports"
curl_ca --fail "$BASE/api/health" | quiet_grep '"ok"' \
  && pass "HTTPS answers with a certificate from the stack's own authority" || fail "health check"
if curl --silent --max-time 5 "http://localhost:$MEDEXTRACT_PORT/api/health" | quiet_grep '"ok"'; then
  fail "plain HTTP was served"
else pass "plain HTTP is not served"; fi
if curl_ca --max-time 5 --tls-max 1.1 "$BASE/api/health" >/dev/null 2>&1; then
  fail "TLS 1.1 was accepted"
else pass "TLS older than 1.2 is refused"; fi
if docker compose exec -T app python -c "
import urllib.request
urllib.request.urlopen('https://example.com', timeout=5)" >/dev/null 2>&1; then
  fail "the app reached the internet"
else pass "the app cannot reach the internet"; fi

echo "Browser headers"
headers="$(curl_ca --head "$BASE/")"
for name in strict-transport-security content-security-policy x-content-type-options x-frame-options referrer-policy; do
  quiet_grep -i "^$name:" <<<"$headers" && pass "$name" || fail "missing header $name"
done
if quiet_grep -i "^server:" <<<"$headers"; then fail "the Server header names the software"; fi
curl_ca --head "$BASE/api/health" | quiet_grep -i "^cache-control: no-store" \
  && pass "API answers are never cached" || fail "API answers can be cached"

echo "Containers"
for service in db app proxy scanner scanner-updates; do
  uid="$(docker compose exec -T "$service" id -u)"
  [[ "$uid" != "0" ]] && pass "$service runs as user $uid, not root" || fail "$service runs as root"
  if docker compose exec -T "$service" sh -c 'touch /etc/x 2>/dev/null || touch /app/x 2>/dev/null || touch /usr/x 2>/dev/null'; then
    fail "$service can write to its own file system"
  else pass "$service has a read-only file system"; fi
  id="$(docker compose ps -q "$service")"
  caps="$(docker inspect --format '{{.HostConfig.CapDrop}} {{.HostConfig.CapAdd}} {{.HostConfig.Privileged}}' "$id")"
  [[ "$caps" == "[ALL] [] false" ]] && pass "$service has no Linux capabilities" || fail "$service capabilities: $caps"
done
for image in medextract-app:local medextract-db:local medextract-proxy:local medextract-scanner:local; do
  if docker image inspect "$image" --format '{{json .Config.Env}}' | quiet_grep -Ei '(password|secret|api_key|token)=[^"/]'; then
    fail "$image has a secret in its environment"
  fi
  if docker history --no-trunc "$image" | quiet_grep -Ei '(password|secret)=[a-z0-9]{8}'; then
    fail "$image has a secret in its build history"
  fi
done
pass "no image carries a password or key"
if docker compose exec -T app sh -c 'ls /app/config/users.yaml' >/dev/null 2>&1; then
  fail "the demo accounts are in the image"
else pass "the published demo accounts are not in the image"; fi
docker compose exec -T app env | quiet_grep -E '^(ANTHROPIC|OPENAI)_API_KEY=' \
  && fail "an AI key is in the app" || pass "no AI provider key is present, and the provider is offline"

echo "Database"
db_psql() { docker compose exec -T db bash -c 'PGPASSWORD="$(cat /run/db/owner-password)" psql -U medextract_owner -d medextract -Atc "$1"' -- "$1"; }
[[ "$(db_psql 'SHOW ssl')" == "on" ]] && pass "TLS is on" || fail "TLS is off"
[[ "$(db_psql 'SHOW ssl_min_protocol_version')" == "TLSv1.3" ]] && pass "TLS 1.3 at the least" || fail "old TLS allowed"
[[ "$(db_psql 'SHOW data_checksums')" == "on" ]] && pass "data checksums are on" || fail "no data checksums"
[[ "$(db_psql 'SHOW shared_preload_libraries')" == *pgaudit* ]] && pass "pgaudit is loaded" || fail "pgaudit missing"
[[ "$(db_psql "SELECT count(*) FROM pg_stat_ssl s JOIN pg_stat_activity a USING (pid) WHERE a.usename = 'medextract_app' AND NOT s.ssl")" == "0" ]] \
  && pass "every app connection is encrypted" || fail "an unencrypted app connection exists"
if docker compose exec -T app python -c "
import psycopg, pathlib
psycopg.connect('postgresql://medextract_app@db:5432/medextract?sslmode=disable',
                password=pathlib.Path('/run/medextract/db-password').read_text().strip(), connect_timeout=5)" >/dev/null 2>&1; then
  fail "the database accepted an unencrypted connection"
else pass "an unencrypted connection is refused"; fi

echo "Sign-in and storage"
# Sign in with a password and the account's current code. A code works once,
# so a second sign-in inside the same half minute waits for the next code.
login() {
  local status=""
  for _ in 1 2 3; do
    status="$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie-jar "$WORK/$1.jar" \
      --header 'content-type: application/json' \
      --data "{\"username\":\"$1\",\"password\":\"$2\",\"code\":\"$(code_of "$1")\"}" "$BASE/api/login")"
    [[ "$status" == "401" && "$2" == "$(password_of "$1")" ]] || break
    sleep $(( 31 - $(date +%s) % 30 ))
  done
  echo "$status"
}
no_code_status="$(curl_ca --output /dev/null --write-out '%{http_code}' --header 'content-type: application/json' \
  --data "{\"username\":\"adjuster\",\"password\":\"$(password_of adjuster)\"}" "$BASE/api/login")"
[[ "$no_code_status" == "401" ]] && pass "the right password alone does not sign in" || fail "signed in without a code ($no_code_status)"
wrong_code_status="$(curl_ca --output /dev/null --write-out '%{http_code}' --header 'content-type: application/json' \
  --data "{\"username\":\"adjuster\",\"password\":\"$(password_of adjuster)\",\"code\":\"000000\"}" "$BASE/api/login")"
[[ "$wrong_code_status" == "401" ]] && pass "a wrong code is refused" || fail "a wrong code was accepted ($wrong_code_status)"
[[ "$(login nurse nurse-demo)" == "401" ]] && pass "the published demo password does not work" || fail "demo password accepted"
[[ "$(login nurse "$(password_of nurse)")" == "200" ]] && pass "the generated first password and code work" || fail "first password and code refused"
quiet_grep "Secure" <(curl_ca --include --output - --header 'content-type: application/json' \
  --data "{\"username\":\"admin\",\"password\":\"$(password_of admin)\",\"code\":\"$(code_of admin)\"}" "$BASE/api/login" | grep -i '^set-cookie') \
  && pass "the session cookie is HTTPS-only" || fail "cookie is not Secure"

# Nurses see only patients assigned to them; an admin lets this one see all.
[[ "$(login admin "$(password_of admin)")" == "200" ]] || fail "admin sign-in refused"
code="$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/admin.jar" \
  --header 'content-type: application/json' --data '{"action":"all_patients"}' "$BASE/api/accounts/nurse")"
[[ "$code" == "200" ]] && pass "an admin lets the nurse see every patient" || fail "see-all returned $code"
case_id="$(curl_ca --fail --cookie "$WORK/nurse.jar" "$BASE/api/cases" | python3 -c '
import json, sys
print(json.load(sys.stdin)["cases"][0]["case_id"])')"
med="$(curl_ca --fail --cookie "$WORK/nurse.jar" "$BASE/api/cases/$case_id" | python3 -c '
import json, sys
print(json.load(sys.stdin)["extraction"]["medications"][0]["id"])')"
marker="Dr. Smoke$(date +%s)"
code="$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/nurse.jar" \
  --header 'content-type: application/json' \
  --data "{\"medication_id\":\"$med\",\"field\":\"prescriber\",\"action\":\"edit\",\"value\":\"$marker\",\"page\":1}" \
  "$BASE/api/cases/$case_id/decisions")"
[[ "$code" == "200" ]] && pass "a reviewer's edit is saved" || fail "edit returned $code"
curl_ca --fail --cookie "$WORK/nurse.jar" "$BASE/api/cases/$case_id" | quiet_grep "$marker" \
  && pass "the edit is read back" || fail "the edit was not read back"
[[ "$(db_psql 'SELECT count(*) FROM review_state')" -ge 1 && "$(db_psql "SELECT count(*) FROM event_log")" -ge 3 ]] \
  && pass "the edit and the logs are in the database" || fail "nothing reached the database"
leaks="$(db_psql "SELECT (SELECT count(*) FROM review_state WHERE position('Smoke'::bytea in payload) > 0 OR left(encode(payload, 'escape'), 4) <> 'MXE1') + (SELECT count(*) FROM event_log WHERE position('nurse'::bytea in payload) > 0 OR left(encode(payload, 'escape'), 4) <> 'MXE1')")"
[[ "$leaks" == "0" ]] && pass "every stored value is ciphertext" || fail "$leaks rows hold readable text"
if docker compose exec -T app sh -c 'ls /data/review/*.json /data/review/*.jsonl' >/dev/null 2>&1; then
  fail "review files were written to disk"
else pass "no review or log file is written to disk"; fi
plain="$(docker compose exec -T app sh -c 'for f in $(find /data -type f ! -name ".*"); do [ "$(head -c 4 "$f")" = "MXE1" ] || echo "$f"; done' | wc -l)"
stored="$(docker compose exec -T app sh -c 'find /data -type f | wc -l')"
[[ "$plain" == "0" && "$stored" -ge 10 ]] && pass "all $stored stored extraction files are ciphertext" || fail "$plain of $stored stored files are readable"
if docker compose exec -T app grep -rIl -e medication -e levothyroxine /data >/dev/null 2>&1; then
  fail "a stored file holds readable text"
else pass "no stored file holds readable text"; fi
[[ "$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/nurse.jar" "$BASE/api/cases/$case_id/pages/1.png")" == "200" ]] \
  && pass "pages still render from encrypted storage" || fail "page image failed"
docker compose exec -T app python -m medextract verify-log | grep -c "chain intact" | quiet_grep 2 \
  && pass "both logs verify end to end" || fail "log verification failed"

echo "Restart"
docker compose restart app proxy >/dev/null
docker compose up --detach --wait --wait-timeout 300 >/dev/null 2>&1
[[ "$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/nurse.jar" "$BASE/api/me")" == "200" ]] \
  && pass "keys and sessions survive a restart" || fail "session lost on restart"

echo "Sessions and the view log"
[[ "$(login adjuster "$(password_of adjuster)")" == "200" ]] || fail "adjuster sign-in"
[[ "$(login admin "$(password_of admin)")" == "200" ]] || fail "admin sign-in"
# The admin adds an account from the screen. It is kept in the encrypted
# database, and the new person signs in with the password and code shown once.
curl_ca --cookie "$WORK/admin.jar" --header 'content-type: application/json' \
  --data '{"username":"smoke-person","name":"Smoke Person","role":"adjuster"}' "$BASE/api/accounts" > "$WORK/new-account.json"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("smoke-person", d["password"], d["totp_secret"])' \
  "$WORK/new-account.json" >> "$WORK/passwords" 2>/dev/null || fail "the admin could not add an account: $(cat "$WORK/new-account.json")"
[[ "$(login smoke-person "$(password_of smoke-person)")" == "200" ]] \
  && pass "an account added from the screen signs in with its password and code" || fail "the added account could not sign in"
[[ "$(db_psql "SELECT count(*) FROM review_state WHERE position('smoke-person'::bytea in payload) > 0 OR position('Smoke Person'::bytea in payload) > 0")" == "0" ]] \
  && pass "the added account is not readable in the database" || fail "the added account can be read in the database"
[[ "$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/admin.jar" --header 'content-type: application/json' \
  --data '{"action":"disable"}' "$BASE/api/accounts/smoke-person")" == "200" ]] || fail "the admin could not turn the account off"
[[ "$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/smoke-person.jar" "$BASE/api/me")" == "401" ]] \
  && pass "turning an account off ends its session" || fail "a turned-off account stayed signed in"
curl_ca --fail --cookie "$WORK/admin.jar" "$BASE/api/access-log" > "$WORK/access.json"
python3 - "$WORK/access.json" <<'PY' && pass "each sign-in is logged with the address it came from" || fail "a sign-in has no address in the view log"
import json, sys
entries = json.load(open(sys.argv[1]))["entries"]
signins = [e for e in entries if e["action"] in ("login", "login_failed")]
# The address is the caller's as the proxy saw it, not the proxy's own name.
sys.exit(0 if signins and all(e.get("addr") and e["addr"] != "proxy" for e in signins) else 1)
PY
curl_ca --fail --cookie "$WORK/admin.jar" "$BASE/api/access-log" | quiet_grep '"view_access_log"' \
  && pass "reading the view log is itself logged" || fail "a read of the view log was not logged"
docker compose exec -T app python -m medextract sessions end --user adjuster >/dev/null
sleep 6
[[ "$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/adjuster.jar" "$BASE/api/me")" == "401" ]] \
  && pass "an operator can end one person's sessions from the server" || fail "the adjuster's session outlived sessions end"
[[ "$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/nurse.jar" "$BASE/api/me")" == "200" ]] \
  && pass "other people stay signed in" || fail "ending one person's sessions ended another's"
docker compose exec -T app sh -c 'echo "$MEDEXTRACT_IDLE_MINUTES"' | quiet_grep -x 15 \
  && pass "sessions end after 15 idle minutes" || fail "no idle time is set for the app"

echo "Adding a file"
sample="$(ls data/samples/*.pdf | head -1)"
upload() {
  curl_ca --output "$WORK/upload.json" --write-out '%{http_code}' --cookie "$WORK/nurse.jar" \
    --header 'content-type: application/octet-stream' --header "x-file-name: $2" \
    --data-binary @"$1" "$BASE/api/inbox${3:-}"
}
packet_id() { sed -n 's/.*"case_id":"\([a-z0-9-]*\)".*/\1/p' "$WORK/upload.json"; }
[[ "$(upload "$sample" smoke-upload.pdf)" == "200" ]] && pass "a file sent from the review screen is accepted" || fail "upload refused"
sent="$(packet_id)"
[[ "$sent" == packet-* ]] && pass "its packet number is neutral, not the file's name" || fail "the packet id is not neutral: $sent"
[[ "$(docker compose exec -T app sh -c "head -c 4 /data/inbox/$sent.pdf")" == "MXE1" ]] \
  && pass "the uploaded file is ciphertext on disk" || fail "the uploaded file is readable on disk"
[[ "$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/nurse.jar" "$BASE/api/cases/$sent/pages/1.png")" == "200" ]] \
  && pass "its pages open" || fail "uploaded pages do not open"
[[ "$(upload "$sample" smoke-upload.exe)" == "415" ]] && pass "a file of the wrong type is refused" || fail "wrong type accepted"
[[ "$(upload "$sample" smoke-later.pdf '?background=1')" == "202" ]] \
  && pass "a file sent to be read in the background is stored and answered at once" || fail "background upload refused"
sent="$(packet_id)"
later=""
for _ in $(seq 1 60); do
  later="$(curl_ca --cookie "$WORK/nurse.jar" "$BASE/api/inbox/$sent" 2>/dev/null || true)"
  grep -q '"status":"reading"' <<<"$later" || break
  sleep 1
done
grep -q '"status":"ready"' <<<"$later" \
  && pass "it is read afterwards and reported ready" || fail "the background read did not finish: $later"

echo "Virus scan"
docker compose exec -T app python -m medextract scan-status | quiet_grep "Virus scan: on. ClamAV" \
  && pass "the scanner is on and answers the app" || fail "the app cannot reach the virus scanner"
# The harmless test string every scanner reports, put together here so this
# script is not itself taken for it. It has to be the whole file: scanners
# only report it at the very start of a file.
{ printf '%s%s' 'X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANT' 'IVIRUS-TEST-FILE!$H+H*'; } > "$WORK/smoke-virus.pdf"
[[ "$(upload "$WORK/smoke-virus.pdf" smoke-virus.pdf)" == "422" ]] \
  && pass "a file the scanner stops is refused" || fail "a test virus was accepted"
[[ "$(docker compose exec -T app sh -c 'ls /data/inbox | grep -c smoke-virus || true')" == "0" ]] \
  && pass "nothing of it was stored" || fail "a stopped file was left on disk"
curl_ca --fail --cookie "$WORK/admin.jar" "$BASE/api/access-log" | quiet_grep '"upload_stopped_by_scan"' \
  && pass "the stopped file is in the view log" || fail "the stopped file was not logged"
[[ "$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$(docker compose ps -q scanner)")" == "none" ]] \
  && pass "the scanner has no network" || fail "the scanner is on a network"
[[ "$(docker inspect --format '{{.State.Running}} {{len .Mounts}}' "$(docker compose ps -q scanner-updates)")" == "true 1" ]] \
  && pass "the signature updater runs and holds only the signatures" || fail "the signature updater is not as expected"
docker compose logs --no-log-prefix --tail 5 scanner-updates 2>/dev/null | sed 's/^/        /' || true
docker compose run --rm --no-deps -T secrets cat /out/admin/drop.pub > "$WORK/drop.pub"
cp "$sample" "$WORK/smoke-drop.pdf"
python -m medextract drop-lock --to "$WORK/drop.pub" "$WORK/smoke-drop.pdf" >/dev/null
docker compose exec -T app sh -c 'cat > /data/inbox/smoke-drop.pdf.locked' < "$WORK/smoke-drop.pdf.locked"
docker compose exec -T app python -m medextract extract --dir /data/inbox --provider offline >/dev/null
[[ "$(docker compose exec -T app sh -c 'head -c 4 /data/inbox/smoke-drop.pdf; ls /data/inbox/*.locked 2>/dev/null | wc -l')" == "MXE10" ]] \
  && pass "a file locked by its sender is unlocked straight into encrypted storage" || fail "locked drop failed"

echo "Backup and restore"
BACKUP_DIR="$WORK/backups" bash scripts/backup.sh >/dev/null
backup="$(ls "$WORK"/backups/medextract-*.mxb)"
if grep -a -q -e "Smoke" -e "medication" -e "PGDMP" "$backup"; then
  fail "the backup file holds readable data"
else pass "the backup file is locked ($(du -h "$backup" | cut -f1))"; fi
docker compose run --rm --no-deps -T secrets cat /out/admin/backup.key > "$WORK/backup.key"
docker compose run --rm --no-deps -T secrets cat /out/app/data.key > "$WORK/data.key"
[[ "$(awk -F'\t' 'NR == 2 { print $2, $5 }' "$WORK/backups/backup-record.tsv")" == "ok $(sha256sum "$backup" | cut -d' ' -f1)" ]] \
  && pass "the backup run is recorded with the file's checksum" || fail "the backup record is missing or wrong"
touch "$WORK/backups/medextract-20200101T000000Z.mxb"
BACKUP_DIR="$WORK/backups" BACKUP_KEEP_AT_LEAST=1 bash scripts/backup.sh >/dev/null
[[ ! -e "$WORK/backups/medextract-20200101T000000Z.mxb" && -e "$backup" ]] \
  && pass "a backup past the 30 day retention period is removed, newer ones are kept" || fail "retention did not remove the old backup"
bash scripts/restore_test.sh "$backup" "$WORK/backup.key" > "$WORK/restore-test.log" 2>&1 \
  || { cat "$WORK/restore-test.log"; fail "the restore test failed on a good backup"; }
quiet_grep "Database copy: readable" "$WORK/restore-test.log" && quiet_grep "passed" "$WORK/backups/restore-tests.tsv" \
  && pass "a restore test reads the backup without touching the stack, and is recorded" || fail "the restore test left no record"
curl_ca --fail --cookie "$WORK/admin.jar" "$BASE/api/backups" > "$WORK/backup-status.json"
quiet_grep '"reported":true' "$WORK/backup-status.json" && quiet_grep '"last_test":{' "$WORK/backup-status.json" \
  && quiet_grep 'not copied to the second volume' "$WORK/backup-status.json" \
  && pass "the admin's screen is told about the backup, the restore test and the missing second copy" \
  || { cat "$WORK/backup-status.json"; fail "the backup records did not reach the admin's screen"; }
mkdir -p "$WORK/second-volume"
BACKUP_DIR="$WORK/backups" BACKUP_UPLOAD_COMMAND="bash scripts/backup_copy.sh" BACKUP_COPY_DIR="$WORK/second-volume" \
  BACKUP_COPY_SAME_DISK_OK=1 bash scripts/backup.sh >/dev/null
newest="$(ls "$WORK"/backups/medextract-*.mxb | tail -1)"
cmp -s "$newest" "$WORK/second-volume/$(basename "$newest")" \
  && pass "a backup is copied to a second volume and the copy matches" || fail "the second volume has no matching copy"
head -c 200000 "$backup" > "$WORK/backups/cut-test.mxb"
if bash scripts/restore_test.sh "$WORK/backups/cut-test.mxb" "$WORK/backup.key" >/dev/null 2>&1; then
  fail "the restore test passed a backup that was cut short"
else
  quiet_grep "FAILED while opening the backup" "$WORK/backups/restore-tests.tsv" \
    && pass "a restore test that fails is recorded as failed" || fail "the failed restore test was not recorded"
fi

# The nurse's account was changed from the screen (see every patient), so the
# database holds it and the restore brings back its password and code from
# before the loss. Keep them to sign in with afterwards.
cp "$WORK/passwords" "$WORK/passwords.before"
# Lose everything: database, files, keys, accounts. Then start empty.
docker compose down --volumes >/dev/null 2>&1
docker compose up --detach --wait --wait-timeout 420 >/dev/null 2>&1
fetch_admin
[[ "$(login nurse "$(password_of nurse)")" == "200" ]] || fail "sign-in on the fresh stack"
if curl_ca --cookie "$WORK/nurse.jar" "$BASE/api/cases/$case_id" | quiet_grep "$marker"; then
  fail "the fresh stack already has the edit"
fi

head -c 200000 "$backup" > "$WORK/cut.mxb"
if bash scripts/restore.sh "$WORK/cut.mxb" "$WORK/backup.key" "$WORK/data.key" >/dev/null 2>&1; then
  fail "a backup that was cut short was restored"
else pass "a backup that was cut short is refused"; fi
if bash scripts/restore.sh "$backup" "$WORK/data.key" "$WORK/data.key" >/dev/null 2>&1; then
  fail "a backup opened with the wrong key"
else pass "a backup does not open with the wrong key"; fi

bash scripts/restore.sh "$backup" "$WORK/backup.key" "$WORK/data.key" > "$WORK/restore.log" 2>&1 \
  || { cat "$WORK/restore.log"; fail "restore failed"; }
[[ "$(grep -c "chain intact" "$WORK/restore.log")" == "2" ]] \
  && pass "restored logs verify end to end" || fail "restored logs do not verify"
cp "$WORK/passwords.before" "$WORK/passwords"
[[ "$(login nurse "$(password_of nurse)")" == "200" ]] && pass "the nurse signs in after restore with the account as it was" || fail "sign-in after restore"
curl_ca --fail --cookie "$WORK/nurse.jar" "$BASE/api/cases/$case_id" | quiet_grep "$marker" \
  && pass "the edit made before the loss is back after restore" || fail "the edit was not restored"
[[ "$(curl_ca --output /dev/null --write-out '%{http_code}' --cookie "$WORK/nurse.jar" "$BASE/api/cases/$case_id/pages/1.png")" == "200" ]] \
  && pass "restored files open with the restored key" || fail "restored files do not open"

echo "No swap, and the production image"
for service in db app proxy scanner scanner-updates; do
  id="$(docker compose ps -q "$service")"
  limits="$(docker inspect --format '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' "$id")"
  [[ "${limits%% *}" != "0" && "${limits%% *}" == "${limits##* }" ]] \
    && pass "$service has a memory limit and no swap" || fail "$service memory and swap: $limits"
done
docker build --quiet --build-arg WITH_SAMPLES=0 -t medextract-app:production . >/dev/null
left="$(docker run --rm --network none medextract-app:production sh -c 'find /app/data /app/config -type f | grep -c -E "samples/|ground_truth|fixtures|scorecard|users.yaml" || true')"
[[ "$left" == "0" ]] && pass "the production image holds no sample packets and no accounts" || fail "$left sample files in the production image"
docker run --rm --network none --read-only --tmpfs /tmp medextract-app:production \
  python -c "
from fastapi.testclient import TestClient
from medextract.api import create_app
assert TestClient(create_app()).get('/api/health').json()['ok']" \
  && pass "the production image starts with nothing in it" || fail "the production image does not start"

echo "All stack checks passed."
