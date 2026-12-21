# Shared by serve.sh (in the model service) and scripts/publish_model.sh (on
# the Mac): talk to a private S3-style bucket such as Cloudflare R2 with
# curl alone. Written for bash 3.2, which is what a Mac has.
#
# Settings, read from the environment:
#   MODEL_STORE_URL     the bucket's address, path style, for R2:
#                       https://<account id>.r2.cloudflarestorage.com/<bucket>
#   MODEL_STORE_KEY_ID  an access key limited to that bucket
#   MODEL_STORE_SECRET  its secret
#   MODEL_STORE_REGION  "auto" for R2 (the default)

store_say() { echo "[model-store] $*" >&2; }

store_ready() {
  if [ -z "${MODEL_STORE_URL:-}" ] || [ -z "${MODEL_STORE_KEY_ID:-}" ] || [ -z "${MODEL_STORE_SECRET:-}" ]; then
    return 1
  fi
}

# store_curl KEY [curl options...]: one signed request for one object.
store_curl() {
  local key="$1"
  shift
  curl --fail --silent --show-error --retry 3 --retry-delay 2 \
    --aws-sigv4 "aws:amz:${MODEL_STORE_REGION:-auto}:s3" \
    --user "${MODEL_STORE_KEY_ID}:${MODEL_STORE_SECRET}" \
    "$@" "${MODEL_STORE_URL%/}/${key}"
}

store_get() { store_curl "$1" --output "$2"; }
store_put() { store_curl "$1" --upload-file "$2"; }

# The size of an object, from its headers, or nothing.
store_size() {
  store_curl "$1" --head 2>/dev/null | tr -d '\r' | awk -F': ' 'tolower($1)=="content-length"{print $2}'
}

store_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | cut -d' ' -f1
  else
    shasum -a 256 "$1" | cut -d' ' -f1
  fi
}

# store_field FILE NAME: the value of "NAME=value" in a note.
store_field() { sed -n "s/^$2=//p" "$1" | head -n 1; }
