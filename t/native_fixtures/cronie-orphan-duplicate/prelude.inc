/* Stand-ins for what crond's crontab database takes from the rest of cronie and from the C library. */
#include <pwd.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

/* macros.h lines 91 and 134; the debug print is left out */
#define Debug(mask, message) do { } while (0)
#define TMIN(a,b) ((a)<(b)?(a):(b))
/* pathnames.h: the system crontab, which is not part of the case */
#define SYSCRONTAB "/etc/crontab"

/* structs.h lines 62 to 89 (Copyright 1988,1990,1993,1994 by Paul Vixie; (c) 2004 by Internet
   Systems Consortium, Inc.; ISC license, the notice is at the top of original.c). The entries of a
   crontab are not looked at here, so the entry type stays opaque. WITH_SELINUX and WITH_INOTIFY are
   taken as not set. */
typedef struct _entry entry;

typedef	struct _user {
	struct _user	*next, *prev;	/* links */
	char		*name;
	char		*tabname;       /* /etc/cron.d/ file name or NULL */
	time_t		mtime;		/* last modtime of crontab */
	entry		*crontab;	/* this person's crontab */
	unsigned	scontext;    /* SELinux security context */
	int		system;		/* is it a system crontab */
} user;

typedef	struct _orphan {
	struct _orphan	*next;		/* link */
	char		*uname;
	char		*fname;
	char		*tabname;
} orphan;

typedef	struct _cron_db {
	user		*head, *tail;	/* links */
	time_t		mtime;		/* last modtime on spooldir */
} cron_db;

/* funcs.h and database.c lines 57 to 60 */
void link_user(cron_db *, user *);
void unlink_user(cron_db *, user *);
user *find_user(cron_db *, const char *, const char *);
static void overwrite_database(cron_db *, cron_db *);
static void process_crontab(const char *, const char *, const char *, cron_db *, cron_db *);

/* database.c line 113 */
static orphan *orphans;

/* The user database. Lookup number i (counted from 0, over the whole run) finds the owner of the
   crontab when bit i of case_lookups is set, and finds nobody when it is clear: a name service
   that is not up yet, or that answers some calls and not others. */
static unsigned case_lookups;
static unsigned case_lookup_count;
static struct passwd case_pw;

static struct passwd *case_getpwnam(const char *name)
{
	unsigned found = (case_lookups >> case_lookup_count) & 1u;

	(void) name;
	if (case_lookup_count < 31)
		case_lookup_count++;
	return found ? &case_pw : NULL;
}
#define getpwnam(name) case_getpwnam(name)

/* The crontab file is there, has the right owner and mode, and is never changed: check_open()
   (database.c lines 68 to 111) gives a descriptor and the same modification time every time. */
#define CASE_FILE_MTIME 1000
static int check_open(const char *tabname, const char *uname, struct passwd *pw, time_t *mtime)
{
	(void) tabname;
	(void) uname;
	(void) pw;
	*mtime = CASE_FILE_MTIME;
	return 3;
}
#define close(fd) ((void) (fd))

/* load_user() (user.c) reads the file into a new user; here the new user has its two names and
   no entries. As there, a failed allocation gives no user at all. free_user() gives a user back. */
static user *load_user(int crontab_fd, struct passwd *pw, const char *uname, const char *fname, const char *tabname)
{
	user *u = calloc(1, sizeof(*u));

	(void) crontab_fd;
	(void) pw;
	(void) uname;
	if (u == NULL)
		return NULL;
	if ((u->name = strdup(fname)) == NULL || (u->tabname = strdup(tabname)) == NULL) {
		free(u->name);
		free(u);
		return NULL;
	}
	return u;
}

static void free_user(user *u)
{
	free(u->name);
	free(u->tabname);
	free(u);
}

#define log_it(user, pid, event, detail, err) do { } while (0)
#define getpid() 0

/* The clock, in seconds. */
static time_t case_now = 100000;

/* What load_database() (database.c lines 450 to 581) and check_inotify_database() do once they
   have decided to read the directories again, for a spool directory that holds the one crontab
   file "a": a new database, the file processed against the old one (line 571), and the old one
   replaced (line 579). */
static void case_reload(cron_db *old_db)
{
	cron_db new_db;

	new_db.mtime = case_now - 1;
	new_db.head = new_db.tail = NULL;
	process_crontab("a", "a", "/s/a", &new_db, old_db);
	overwrite_database(old_db, &new_db);
}
