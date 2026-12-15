#!/usr/bin/env bash
# Runs inside the Linux clone's t/ folder (call it through w.sh). Makes sure the collection is on this machine at the
# pinned commit (its own folder, outside every repository; none of it is compiled or run here), then makes count A.
# Usage: count-a.sh OUT.json
set -u
export PATH="$HOME/.cargo/bin:$PATH"
PIN=976f1cdc
C="$HOME/corpora/thealgorithms"
if [ ! -d "$C/.git" ]; then
  mkdir -p "$HOME/corpora"
  git clone --quiet https://github.com/TheAlgorithms/Rust "$C" || exit 1
fi
git -C "$C" checkout --quiet "$PIN" 2>/dev/null \
  || { git -C "$C" fetch --quiet origin && git -C "$C" checkout --quiet "$PIN"; } || exit 1
HEAD="$(git -C "$C" rev-parse HEAD)"
case "$HEAD" in "$PIN"*) ;; *) echo "the collection is at $HEAD, not $PIN"; exit 1;; esac
[ -z "$(git -C "$C" status --porcelain)" ] || { echo "the collection has local changes"; exit 1; }
READER="$(git rev-parse HEAD)"
[ -z "$(git status --porcelain -- .)" ] || echo "note: the reader's clone has files laid over the commit $READER"
echo "collection $HEAD   reader $READER   $(find "$C/src" -name '*.rs' | wc -l) files"
python3 "$(dirname "${BASH_SOURCE[0]}")/count-a.py" "$1" "$C/src" "$HEAD" "$READER"
