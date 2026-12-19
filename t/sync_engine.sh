#!/usr/bin/env bash
# t/sync_engine.sh: bring dawnr's pinned copy of the t engine (t/ENGINE.md) up to a commit of
# github.com/trestoncuzzort/t-language (t-proof-engine until 2026-10), where engine changes land first.
#
#   bash t/sync_engine.sh [ENGINE_CHECKOUT] [COMMIT]
#
# ENGINE_CHECKOUT defaults to ../t-language beside this repository; COMMIT defaults to its origin/main after a
# fetch. Every file the engine tracks under t/ at COMMIT is written over this repository's t/, except the files
# dawnr owns (OWNED below). A file the previous pin tracked and COMMIT no longer does is listed and stays. The new pin
# is recorded in t/ENGINE.md. Nothing is committed: read `git status` and run the tests that import what changed.
#
#   TAKE="t/a.py t/b.py" bash t/sync_engine.sh ...   take the engine's version of these although dawnr's copy differs
#                                                    from every version the engine ever had (read the diff first)
#   DROP="t/c.py" bash t/sync_engine.sh ...          delete these, which the engine dropped
set -euo pipefail
export LC_ALL=C   # sort and comm must agree on one collation

here="$(cd "$(dirname "$0")/.." && pwd)"
eng="${1:-$here/../t-language}"
want="${2:-}"

# dawnr's own file of the same name: its pipeline (t/loop_train.py) needs `datasets`, the engine needs nothing
# The sandbox helper originated here and is also packaged by the standalone
# engine. Its restored engine copy was checked byte-for-byte before this pin.
OWNED=(t/requirements.txt t/landlock_exec.py)
# On 2026-10-13 the engine became the language alone (its commit b5cfc74) and took dawnr's pipeline, its tables and
# the PX4 comparison out of these documents. dawnr still has all of that, so its own versions stay.
OWNED+=(t/README.md t/RELATED-WORK.md t/RUN-ON-MACOS.md t/RUN-ON-WINDOWS.md t/algoveri/MAPPING.md
        t/algoveri/README.md t/autonomy/README.md t/flight/README.md t/vericoding/README.md)

git -C "$eng" fetch -q origin
[ -n "$want" ] || want=origin/main
commit=$(git -C "$eng" rev-parse --verify "$want^{commit}")
prev=$(sed -n 's/^Pinned commit: `\([0-9a-f]\{40\}\)`.*/\1/p' "$here/t/ENGINE.md")
[ -n "$prev" ] || { echo "t/ENGINE.md names no pinned commit" >&2; exit 1; }

in_list() { local want="$1" f; shift; for f in "$@"; do [ "$want" = "$f" ] && return 0; done; return 1; }
owned() { in_list "$1" "${OWNED[@]}"; }

# A file the engine adds at COMMIT that dawnr already tracks may be dawnr's own file of the same name: extracting would
# overwrite it silently (2026-10-07: the engine's new t/repair.py would have replaced dawnr's model-repair loop). It is
# the engine's when its content is an object of the engine's repository, since git names a blob by its content
# (https://git-scm.com/book/en/v2/Git-Internals-Git-Objects): that is how the files imported one at a time since the
# pin are told apart (t/ENGINE.md). One changed here after its import is neither, and is refused until TAKE names it.
clash=()
while IFS= read -r f; do
  owned "$f" && continue
  in_list "$f" ${TAKE:-} && continue
  blob=$(git -C "$here" ls-files -s -- "$f" | cut -d' ' -f2)
  [ -n "$blob" ] || continue
  git -C "$eng" cat-file -e "$blob" 2>/dev/null || clash+=("$f")
done < <(comm -13 <(git -C "$eng" ls-tree -r --name-only "$prev" -- t | sort) \
                  <(git -C "$eng" ls-tree -r --name-only "$commit" -- t | sort))
if [ "${#clash[@]}" -gt 0 ]; then
  echo "refused: t-language ${commit:0:8} adds files dawnr already owns; rename them in the engine, list them in OWNED, or read the diff and name them in TAKE:" >&2
  printf '  %s\n' "${clash[@]}" >&2
  exit 1
fi

excl=()
for f in "${OWNED[@]}"; do excl+=(--exclude="$f"); done
git -C "$eng" archive "$commit" -- t | tar -x -C "$here" "${excl[@]}"

# What the engine dropped is not garbage here: the same commit b5cfc74 removed 463 files dawnr's documents, tests and
# corpora still use. They are dawnr's from now on; only a file named in DROP is deleted.
gone=0; kept=0
while IFS= read -r f; do
  owned "$f" && continue
  [ -e "$here/$f" ] || continue
  if in_list "$f" ${DROP:-}; then rm -f -- "$here/$f"; echo "deleted (no longer in the engine): $f"; gone=$((gone + 1))
  else echo "kept, dawnr's now (no longer in the engine): $f"; kept=$((kept + 1)); fi
done < <(comm -23 <(git -C "$eng" ls-tree -r --name-only "$prev" -- t | sort) \
                  <(git -C "$eng" ls-tree -r --name-only "$commit" -- t | sort))

when=$(git -C "$eng" show -s --format=%cs "$commit")
# into a file beside it and back: POSIX sed has no -i, and macOS's takes the next word as a suffix
sed "s/^Pinned commit: \`[0-9a-f]\{40\}\`.*/Pinned commit: \`$commit\` (t-language, $when)/" "$here/t/ENGINE.md" > "$here/t/ENGINE.md.new"
mv "$here/t/ENGINE.md.new" "$here/t/ENGINE.md"

echo "t/ synced to t-language $commit ($when), previous pin ${prev:0:8}; $gone file(s) deleted, $kept the engine dropped stay here"
git -C "$here" status --short -- t | head -40
