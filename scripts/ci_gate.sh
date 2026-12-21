#!/usr/bin/env bash
# Read the sample packets with this checkout and with a base revision, and
# apply the eval gate.
#
#   scripts/ci_gate.sh <base-ref>
#
# The candidate is the working tree. The baseline is the reader's code and
# config at <base-ref>, run over the SAME packets and graded on the SAME labels
# (the working tree's), so a change to the packets and a change to the reader
# are never confused. The policy is read from <base-ref> when it exists there,
# so a pull request cannot loosen the threshold it is judged by.
#
# Exit code: 0 passed, 1 blocked, 2 error. Report: $EVALGATE_OUT/report.md.
set -uo pipefail

base_ref="${1:?usage: scripts/ci_gate.sh <base-ref>}"
python="${PYTHON:-python}"
root="$(git rev-parse --show-toplevel)" || exit 2
out="${EVALGATE_OUT:-$root/reports/ci/gate}"
base_tree="$(mktemp -d)"
trap 'git -C "$root" worktree remove --force "$base_tree" >/dev/null 2>&1; rm -rf "$base_tree"' EXIT

fail() {
  echo "error: $*" >&2
  exit 2
}

rm -rf "$out"
mkdir -p "$out"
unset MEDEXTRACT_DATA_KEY_FILE

MEDEXTRACT_ROOT="$root" PYTHONPATH="$root/src" MEDEXTRACT_OUTPUT="$out/candidate" \
  "$python" -m medextract extract --all --provider offline >"$out/candidate.log" 2>&1 \
  || { cat "$out/candidate.log" >&2; fail "this change could not read the sample packets"; }

git -C "$root" worktree add --quiet --detach "$base_tree" "$base_ref" \
  || fail "cannot check out $base_ref"
rm -rf "$base_tree/data/samples"
cp -R "$root/data/samples" "$base_tree/data/samples"
MEDEXTRACT_ROOT="$base_tree" PYTHONPATH="$base_tree/src" MEDEXTRACT_OUTPUT="$out/baseline" \
  "$python" -m medextract extract --all --provider offline >"$out/baseline.log" 2>&1 \
  || { cat "$out/baseline.log" >&2; fail "the code at $base_ref could not read the sample packets"; }

policy="$root/config/evalgate.toml"
if git -C "$root" cat-file -e "$base_ref:config/evalgate.toml" 2>/dev/null; then
  git -C "$root" show "$base_ref:config/evalgate.toml" >"$out/base_policy.toml"
  policy="$out/base_policy.toml"
fi

MEDEXTRACT_ROOT="$root" PYTHONPATH="$root/src" "$python" -m medextract gate \
  --candidate "$out/candidate" --baseline "$out/baseline" --policy "$policy" \
  --report "$out/report.md" --checks "$out/candidate.jsonl"
