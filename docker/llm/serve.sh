#!/bin/bash
# The model service's entry point.
#
# Without MODEL_STORE_URL it starts llama-server on the model built into the
# image, as before. With it, the model comes from a private bucket (such as
# Cloudflare R2), and a new one is picked up without a rebuild:
#
#   1. The bucket holds the model files and a note, current.txt, naming the
#      one to serve: "file=models/<name>.gguf", "sha256=<hash>", "name=<name>".
#      scripts/publish_model.sh writes the note last, after the upload is
#      complete, so a half-uploaded file is never named.
#   2. At start and every MODEL_CHECK_SECONDS (300) this reads the note. A file
#      it does not have yet is downloaded beside the others, checked against
#      the hash, and only then put in place.
#   3. When the note names another file than the one running, the server is
#      stopped and started on the new file (a few seconds of no answers).
#   4. Anything that fails (no network, a wrong hash, no note) leaves the
#      running model as it is and is tried again at the next check.
#
# Files are kept in MODEL_DIR (/data/models, a disk that outlives restarts),
# or in /tmp/models when that cannot be written, which only means a new
# download after each restart. Only the file named and the one running are kept.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=store.sh
. "$here/store.sh"

server="${LLAMA_SERVER:-/app/llama-server}"
built_in="${LLAMA_ARG_MODEL:-/srv/model/model.gguf}"
every="${MODEL_CHECK_SECONDS:-300}"

if ! store_ready; then
  [ -n "${MODEL_STORE_URL:-}" ] && store_say "MODEL_STORE_URL is set without its key; serving the built-in model."
  exec "$server" "$@"
fi

dir="${MODEL_DIR:-/data/models}"
if ! mkdir -p "$dir" 2>/dev/null || ! [ -w "$dir" ]; then
  store_say "$dir cannot be written; keeping models in /tmp/models until the next restart."
  dir=/tmp/models
  mkdir -p "$dir"
fi

wanted="$built_in"
wanted_name="built in"
running=""
pid=""

# Read the note and make sure the file it names is here and whole. Sets
# wanted and wanted_name. Returns 1 and changes nothing on any failure.
sync_model() {
  local note="$dir/.current.txt.new" file sha name target
  if ! store_get current.txt "$note" 2>/dev/null; then
    store_say "Could not read current.txt from the bucket; keeping $wanted_name."
    rm -f "$note"
    return 1
  fi
  file="$(store_field "$note" file)"
  sha="$(store_field "$note" sha256)"
  name="$(store_field "$note" name)"
  rm -f "$note"
  case "$file" in
    "" | */../* | ../*) store_say "current.txt names no usable file; keeping $wanted_name."; return 1 ;;
  esac
  if [ "${#sha}" -ne 64 ]; then
    store_say "current.txt has no sha256; keeping $wanted_name."
    return 1
  fi
  target="$dir/$sha.gguf"
  if ! [ -f "$target" ]; then
    store_say "Downloading ${name:-$file}."
    if ! store_get "$file" "$target.part"; then
      store_say "Download of $file failed; keeping $wanted_name."
      rm -f "$target.part"
      return 1
    fi
    if [ "$(store_sha256 "$target.part")" != "$sha" ]; then
      store_say "$file does not match its sha256; keeping $wanted_name."
      rm -f "$target.part"
      return 1
    fi
    mv "$target.part" "$target"
    store_say "Downloaded and checked ${name:-$file}."
  fi
  wanted="$target"
  wanted_name="${name:-$file}"
  # Keep the wanted file and the one running; remove older ones.
  for old in "$dir"/*.gguf; do
    [ -e "$old" ] || continue
    [ "$old" = "$wanted" ] || [ "$old" = "$running" ] || rm -f "$old"
  done
}

start_server() {
  store_say "Serving $wanted_name."
  LLAMA_ARG_MODEL="$wanted" "$server" "$@" &
  pid=$!
  running="$wanted"
}

stop_server() {
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    kill -TERM "$pid" 2>/dev/null
    wait "$pid" 2>/dev/null
  fi
  pid=""
}

trap 'stop_server; exit 0' TERM INT

sync_model
start_server "$@"
while true; do
  sleep "$every" &
  wait $!
  if ! kill -0 "$pid" 2>/dev/null; then
    wait "$pid"
    code=$?
    store_say "The server stopped (exit $code)."
    exit "$code"
  fi
  sync_model || continue
  if [ "$wanted" != "$running" ]; then
    store_say "A new model was published: switching to $wanted_name."
    stop_server
    start_server "$@"
  fi
done
