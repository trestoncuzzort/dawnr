    /* crond with one crontab file in its spool directory, owned by the user "a". Nobody changes
       the file. `lookups` says which lookups of that user find them (bit i for lookup i), and
       `reloads` in which of the next two minutes crond reads its directories again (bit t for
       minute t), as it does when any file in /etc/cron.d or the spool directory changes. */
    cron_db db;
    user *u;
    orphan *o;
    unsigned minute;

    db.head = db.tail = NULL;
    db.mtime = 0;
    case_lookups = lookups;
    case_lookup_count = 0;
    case_now = 100000;

    /* cron.c line 361: the database is loaded when crond starts. */
    case_reload(&db);

    for (minute = 0; minute < 2; minute++) {
        unsigned copies = 0;

        case_now += 60;
        /* cron.c lines 396 to 407: every minute, first the orphans, then the directories. */
        check_orphans(&db);
        if ((reloads >> minute) & 1u)
            case_reload(&db);

        /* find_jobs() (cron.c line 590) walks every user of the database and queues the entries
           that are due, and job_add() tells two queued jobs apart by their user and entry
           pointers. So a crontab that is in the database twice has each of its jobs started
           twice in the same minute. One file is one crontab. */
        for (u = db.head; u != NULL; u = u->next)
            copies++;
        __CPROVER_assert(copies <= 1, "database.one_copy_of_a_crontab");
    }

    /* give everything back, so the native run ends without a leak report */
    while ((u = db.head) != NULL) {
        unlink_user(&db, u);
        free_user(u);
    }
    while ((o = orphans) != NULL) {
        orphans = o->next;
        free_orphan(o);
    }
    /* a plain statement after the loop: the gate's check that the end of the harness can be reached
       looks at the statement that follows, and a loop exit jumps past a check placed right behind it */
    case_lookups = 0;
