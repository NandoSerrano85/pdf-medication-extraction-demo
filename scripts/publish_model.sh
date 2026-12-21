#!/bin/bash
# Put a model file in the private bucket and make it the one the model
# service serves. Run it only after the tuned model has been scored and a
# person has said yes (docs/tuning.md).
#
#     scripts/publish_model.sh FILE NAME     upload FILE as models/NAME.gguf, then name it
#     scripts/publish_model.sh --rollback    serve the model named before the last publish
#     scripts/publish_model.sh --show        print what is named now
#
# Needs MODEL_STORE_URL, MODEL_STORE_KEY_ID and MODEL_STORE_SECRET (see
# docker/llm/store.sh). The note current.txt is written last, after the
# upload is complete and its size checked, and the note it replaces is kept
# as previous.txt. The model service picks the change up within five minutes.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=../docker/llm/store.sh
. "$here/../docker/llm/store.sh"

if ! store_ready; then
  echo "Set MODEL_STORE_URL, MODEL_STORE_KEY_ID and MODEL_STORE_SECRET first." >&2
  exit 2
fi
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

case "${1:-}" in
  --show)
    store_get current.txt "$work/current.txt"
    cat "$work/current.txt"
    exit 0
    ;;
  --rollback)
    store_get previous.txt "$work/previous.txt"
    store_get current.txt "$work/current.txt"
    store_put current.txt "$work/previous.txt"
    store_put previous.txt "$work/current.txt"
    echo "Now serving: $(store_field "$work/previous.txt" name)"
    exit 0
    ;;
esac

file="${1:?usage: publish_model.sh FILE NAME}"
name="${2:?usage: publish_model.sh FILE NAME}"
case "$name" in
  *[!A-Za-z0-9._-]*) echo "NAME may use letters, numbers, dot, dash and underscore only." >&2; exit 2 ;;
esac
key="models/$name.gguf"
echo "Working out the file's sha256..."
sha="$(store_sha256 "$file")"
size="$(wc -c < "$file" | tr -d ' ')"
echo "Uploading $file ($size bytes) as $key..."
store_put "$key" "$file" >/dev/null
stored="$(store_size "$key")"
if [ "$stored" != "$size" ]; then
  echo "The bucket holds $stored bytes for $key, not $size. Nothing was named." >&2
  exit 1
fi
printf 'file=%s\nsha256=%s\nname=%s\n' "$key" "$sha" "$name" > "$work/current.txt"
if store_get current.txt "$work/before.txt" 2>/dev/null; then
  store_put previous.txt "$work/before.txt" >/dev/null
fi
store_put current.txt "$work/current.txt" >/dev/null
echo "Published $name (sha256 $sha). The model service switches to it within five minutes."
