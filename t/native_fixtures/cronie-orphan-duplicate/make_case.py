"""Write case.json for the cronie "a crontab is loaded twice after its owner could not be looked up" case
from the files beside this script.

  python3 make_case.py

original.c is src/database.c of cronie-crond/cronie at the pinned revision, fixed.c the same file with the
proposed change (check_orphans() passes the database as the old one too, so process_crontab() finds a copy
that a reload has loaded in the meantime). prelude.inc holds the stand-ins, harness.inc the harness body.

The extracted definitions are the orphan list (free_orphan, check_orphans, find_orphan, add_orphan),
process_crontab, overwrite_database and the three list functions link_user, unlink_user and find_user.
The harness plays crond's start and two of its minutes in the order of the main loop of src/cron.c.

The reference: crontab(1), each user has "their own crontab"; job_add() in src/job.c, "if already on queue,
keep going", which holds one job per user and entry.
"""
import hashlib
import json
import pathlib

root = pathlib.Path(__file__).resolve().parent
REVISION = "eac3e3dddab58a3ac1fbb95c1db265091e38c1a2"


def definition(lines, name, header):
    """A function whose header line starts with `header`; the return type may stand on the line before."""
    line = next(i for i, text in enumerate(lines, 1) if text.startswith(header))
    end = next(i for i, text in enumerate(lines, 1) if i > line and text == "}")
    if not header.split("(")[0].strip().count(" "):
        line -= 1
    return {"name": name, "line": line, "end_line": end, "starts_with": lines[line - 1]}


def source(name, revision):
    lines = (root / name).read_text().split("\n")
    items = [definition(lines, "free_orphan", "free_orphan(orphan *o) {"),
             definition(lines, "check_orphans", "check_orphans(cron_db *db) {"),
             definition(lines, "find_orphan", "find_orphan(const char *uname"),
             definition(lines, "add_orphan", "add_orphan(const char *uname"),
             definition(lines, "process_crontab", "process_crontab(const char *uname"),
             definition(lines, "overwrite_database", "static void overwrite_database(cron_db * old_db"),
             definition(lines, "link_user", "void link_user(cron_db * db"),
             definition(lines, "unlink_user", "void unlink_user(cron_db * db"),
             definition(lines, "find_user", "user *find_user(cron_db * db")]
    return {"file": name, "sha256": hashlib.sha256((root / name).read_bytes()).hexdigest(), "revision": revision,
            "definitions": items}


bounds = json.loads((root / "bounds.json").read_text()) if (root / "bounds.json").exists() else {"unwind": 2, "loops": 0}
case = {
    "format": "dawnr-native-case-v1",
    "id": "cronie-orphan-duplicate",
    "repository": "cronie-crond/cronie",
    "path": "src/database.c",
    "machine": "LP64",
    "sources": {"original": source("original.c", REVISION),
                "fixed": source("fixed.c", REVISION + " with the proposed change")},
    "prelude": (root / "prelude.inc").read_text(),
    "inputs": [{"name": "lookups", "type": "uint32_t"}, {"name": "reloads", "type": "uint32_t"}],
    "harness": (root / "harness.inc").read_text(),
    "assertions": ["database.one_copy_of_a_crontab"],
    "assumptions": 0,
    "models": [],
    "input_domain": ("crond's start and its next two minutes with one crontab file that nobody changes: every "
                     "pattern of lookups of its owner that find them or do not, and every choice of the minutes in "
                     "which crond reads its directories again"),
    "limitations": ("two minutes and one user crontab; the file is always readable and never changes, so "
                    "check_open() and load_user() are stand-ins that succeed; getpwnam() is a stand-in that "
                    "answers from the input; the system crontab, /etc/cron.d, clustering and SELinux are left "
                    "out; the directory reading of load_database() and check_inotify_database() is the stand-in "
                    "case_reload(), which makes the same two calls for the one file; that a crontab which is in "
                    "the database twice has its jobs started twice (find_jobs() and job_add()) is read from the "
                    "code and shown with the real crond, not part of the case"),
}
case.update(bounds)
(root / "case.json").write_text(json.dumps(case, indent=2) + "\n")
print(json.dumps(case["sources"], indent=1))
