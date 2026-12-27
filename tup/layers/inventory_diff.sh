#!/bin/bash
# inventory_diff.sh: the difference between two inventories, which is what a layer added. Sourced by layers/*/build.sh;
# it defines one function and does nothing else.
#
# tup_inventory_diff BEFORE AFTER prints the counts and the three lists, and leaves the counts in n_added, n_removed
# and n_modified for the line the builder prints at the end.
tup_inventory_diff() {
  local key b a added removed modified
  # Key on path, with the hash beside it. Keying on the filename alone makes MODIFIED files invisible, and a layer may
  # modify /etc/profile (the agent layer's pages/01 appends the CA variables to it); a diff that cannot see that is
  # not a diff.
  # A symlink's line is "-> <target> lnk - <path>", so $1 is the literal "->" for every symlink on the system: the old
  # key gave them all the same value, and a link retargeted from /usr/bin/bash to /usr/bin/dash landed in no section
  # at all: not added, not removed, not modified. A symlink's content IS its target, which is what it is keyed on now.
  # The "->" prefix keeps a symlink and a regular file at one path from ever comparing equal.
  # The path is the rest of the line after the columns inventory.sh writes, not the line's last word: a built tup has
  # ".../setuptools/script (dev).tmpl", and two paths that differ only before a space shared one key.
  key='{ if ($1 == "->") {
           at = index($0, " lnk        - ")
           v = substr($0, 4, at - 4); sub(/ +$/, "", v)
           print substr($0, at + 14) "\t->" v
         } else if (match($0, /^[^ ]+ [^ ]+ +[0-9]+ /)) print substr($0, RLENGTH + 1) "\t" $1 }'
  b=$(mktemp); a=$(mktemp)
  # comm and join need one order, and a locale that skips spaces or punctuation does not give paths one
  grep -v '^#' "$1" | awk "$key" | LC_ALL=C sort > "$b"
  grep -v '^#' "$2" | awk "$key" | LC_ALL=C sort > "$a"
  added=$(LC_ALL=C comm -13 <(cut -f1 "$b") <(cut -f1 "$a"))
  removed=$(LC_ALL=C comm -23 <(cut -f1 "$b") <(cut -f1 "$a"))
  modified=$(LC_ALL=C join -t"$(printf '\t')" "$b" "$a" | awk -F'\t' '$2 != $3 {print $1}')
  n_added=$(printf '%s\n' "$added" | grep -c . || true)
  n_removed=$(printf '%s\n' "$removed" | grep -c . || true)
  n_modified=$(printf '%s\n' "$modified" | grep -c . || true)
  echo "# files added:    $n_added"
  echo "# files removed:  $n_removed"
  echo "# files MODIFIED: $n_modified"
  echo "#"
  echo "## added"; printf '%s\n' "$added"
  echo "## removed"; printf '%s\n' "$removed"
  echo "## modified"; printf '%s\n' "$modified"
  rm -f "$b" "$a"
}
