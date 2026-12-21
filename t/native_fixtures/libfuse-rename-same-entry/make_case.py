"""Write case.json for the libfuse "a rename of an entry to itself waits for its own lock" case from the
files beside this script.

  python3 make_case.py

original.c is lib/fuse.c of libfuse/libfuse at the pinned revision, fixed.c the same file with the proposed
change (fuse_lib_rename() answers a rename of an entry to itself before it locks any path). prelude.inc
holds the stand-ins, harness.inc the harness body.

The extracted definitions are the path locks (unlock_path, try_get_path, try_get_path2,
queue_element_wakeup, get_path2, free_path2) and the request handler fuse_lib_rename.

The reference: rename(2), "If oldpath and newpath are existing hard links referring to the same file, then
rename() does nothing and returns a success status"; and libfuse issue 1686, where such a request is never
answered.
"""
import hashlib
import json
import pathlib

root = pathlib.Path(__file__).resolve().parent
REVISION = "12de0f60f9ab7eb2a9f8d84e1d1effcb52da954b"


def definition(lines, name, header):
    """A function whose header line starts with `header`, up to the first line that is a closing brace."""
    line = next(i for i, text in enumerate(lines, 1) if text.startswith(header))
    end = next(i for i, text in enumerate(lines, 1) if i > line and text == "}")
    return {"name": name, "line": line, "end_line": end, "starts_with": lines[line - 1]}


def source(name, revision):
    lines = (root / name).read_text().split("\n")
    items = [definition(lines, "unlock_path", "static void unlock_path(struct fuse *f"),
             definition(lines, "try_get_path", "static int try_get_path(struct fuse *f"),
             definition(lines, "try_get_path2", "static int try_get_path2(struct fuse *f"),
             definition(lines, "queue_element_wakeup", "static void queue_element_wakeup(struct fuse *f"),
             definition(lines, "get_path2", "static int get_path2(struct fuse *f"),
             definition(lines, "free_path2", "static void free_path2(struct fuse *f"),
             definition(lines, "fuse_lib_rename", "static void fuse_lib_rename(fuse_req_t req")]
    return {"file": name, "sha256": hashlib.sha256((root / name).read_bytes()).hexdigest(), "revision": revision,
            "definitions": items}


bounds = json.loads((root / "bounds.json").read_text()) if (root / "bounds.json").exists() else {"unwind": 2, "loops": 0}
case = {
    "format": "dawnr-native-case-v1",
    "id": "libfuse-rename-same-entry",
    "repository": "libfuse/libfuse",
    "path": "lib/fuse.c",
    "machine": "LP64",
    "sources": {"original": source("original.c", REVISION),
                "fixed": source("fixed.c", REVISION + " with the proposed change")},
    "prelude": (root / "prelude.inc").read_text(),
    "inputs": [{"name": "shape", "type": "uint8_t"}, {"name": "olddir", "type": "uint8_t"},
               {"name": "oldname", "type": "uint8_t"}, {"name": "newdir", "type": "uint8_t"},
               {"name": "newname", "type": "uint8_t"}, {"name": "options", "type": "uint8_t"}],
    "harness": (root / "harness.inc").read_text(),
    "assertions": ["rename.does_not_wait_for_its_own_lock", "rename.is_answered_once",
                   "rename.gives_every_lock_back"],
    "assumptions": 3,
    "models": [],
    "input_domain": ("one RENAME request to a file system with three looked-up entries and no other request "
                     "under way: every way the three entries hang in the root and in each other, every source "
                     "and target directory, every source and target name among the three and one that has no "
                     "node, with and without RENAME_EXCHANGE, an open target, hard_remove and a file system "
                     "that refuses; without the requests the kernel answers itself (no source; the source is "
                     "the target's directory or above it; the target is the source's directory or above it)"),
    "limitations": ("one request and one thread: no other request holds a lock, so the mutex and the condition "
                    "variable are left out and wait_path() is a stand-in that tries once more and records a "
                    "wait that cannot end; three entries, at most three levels deep; the text of the two paths is "
                    "not built (add_name() is a stand-in), only the locks are taken; the node table is an "
                    "array, and rename_node(), exchange_node(), hide_node() and the file system's rename() are "
                    "stand-ins, so what a rename does to the table and to the files is not part of the case; "
                    "that the kernel sends a rename of an entry to itself (it does when it holds two dentries "
                    "for the entry) is shown with a mounted file system, not in the case"),
}
case.update(bounds)
(root / "case.json").write_text(json.dumps(case, indent=2) + "\n")
print(json.dumps(case["sources"], indent=1))
