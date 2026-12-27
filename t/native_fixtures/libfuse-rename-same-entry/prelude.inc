/* Stand-ins for what the path locks of libfuse's high-level library take from the rest of lib/fuse.c. */
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/* include/fuse_lowlevel.h lines 45 to 51 */
#define FUSE_ROOT_ID 1
typedef uint64_t fuse_ino_t;
typedef struct fuse_req *fuse_req_t;

/* lib/fuse.c line 52 */
#define RENAME_EXCHANGE		(1 << 1)	/* Exchange source and dest */

/* lib/fuse.c lines 73 to 86 (Copyright (C) 2001-2007 Miklos Szeredi; GNU LGPLv2, the notice is at
   the top of original.c) */
struct lock_queue_element {
	struct lock_queue_element *next;
	pthread_cond_t cond;
	fuse_ino_t nodeid1;
	const char *name1;
	char **path1;
	struct node **wnode1;
	fuse_ino_t nodeid2;
	const char *name2;
	char **path2;
	struct node **wnode2;
	int err;
	bool done : 1;
};

/* lib/fuse.c lines 137 to 158: the fields of a node that the path locks read and write */
struct node {
	fuse_ino_t nodeid;
	struct node *parent;
	char *name;
	int treelock;
};

#define TREELOCK_WRITE -1
#define TREELOCK_WAIT_OFFSET INT_MIN

/* struct fuse, the fields that the extracted functions use */
struct fuse_fs;
struct fuse {
	struct {
		int debug;
		int hard_remove;
	} conf;
	struct fuse_fs *fs;
	struct lock_queue_element *lockq;
	pthread_mutex_t lock;
};

/* One request and one thread: the mutex and the condition variable have nothing to do. */
#define pthread_mutex_lock(m) ((void) (m))
#define pthread_mutex_unlock(m) ((void) (m))
#define pthread_cond_signal(c) ((void) (c))
#define debug_path(f, msg, nodeid, name, wr) do { } while (0)

/* The node table: the root is node 1, the three entries the kernel has looked up are nodes 2 to 4.
   The library keeps them in two hash tables; here they are an array, and (parent, name) is unique
   as it is there. */
#define CASE_LAST_NODE 4
static struct node case_node[CASE_LAST_NODE + 1];
static char case_name[CASE_LAST_NODE + 1][2] = {"", "/", "a", "b", "c"};
static struct fuse case_fuse;

static struct node *get_node(struct fuse *f, fuse_ino_t nodeid)
{
	(void) f;
	return &case_node[nodeid];
}

static struct node *lookup_node(struct fuse *f, fuse_ino_t parent, const char *name)
{
	unsigned i;

	(void) f;
	for (i = 2; i <= CASE_LAST_NODE; i++)
		if (case_node[i].parent->nodeid == parent && strcmp(case_node[i].name, name) == 0)
			return &case_node[i];
	return NULL;
}

/* add_name() (lib/fuse.c line 939) writes one name in front of the path text in the buffer. The text
   of the path is not part of the case, only the locks are, and with the text the model checker ran
   out of memory. The buffer stays as try_get_path() made it. */
static char *add_name(char **buf, unsigned *bufsize, char *s, const char *name)
{
	(void) buf;
	(void) bufsize;
	(void) name;
	return s;
}

/* Whether node x is the directory dir or one of the directories above it. */
static int case_on_the_way_up(const struct node *x, fuse_ino_t dir)
{
	const struct node *n;

	for (n = &case_node[dir]; n->nodeid != FUSE_ROOT_ID; n = n->parent)
		if (n == x)
			return 1;
	return 0;
}

/* What the request does outside the path locks. */
static int case_is_open;	/* the target is open, so the library would hide it */
static int case_fs_result;	/* what the file system's rename() answers */
static int case_fs_calls;
static int case_replies;
static int case_reply;
static int case_stuck;

struct fuse_intr_data {
	int id;
};
#define fuse_prepare_interrupt(f, req, d) ((void) (d))
#define fuse_finish_interrupt(f, req, d) ((void) (d))

static struct fuse *req_fuse_prepare(fuse_req_t req)
{
	(void) req;
	return &case_fuse;
}

static int is_open(struct fuse *f, fuse_ino_t dir, const char *name)
{
	(void) f;
	(void) dir;
	(void) name;
	return case_is_open;
}

static int hide_node(struct fuse *f, const char *oldpath, fuse_ino_t dir, const char *oldname)
{
	(void) f;
	(void) oldpath;
	(void) dir;
	(void) oldname;
	return 0;
}

static int fuse_fs_rename(struct fuse_fs *fs, const char *oldpath, const char *newpath, unsigned int flags)
{
	(void) fs;
	(void) oldpath;
	(void) newpath;
	(void) flags;
	case_fs_calls++;
	return case_fs_result;
}

/* rename_node() and exchange_node() move the entries in the hash tables after the file system has
   renamed the file. The tables are not part of the case, and the locks are given back after them
   either way. */
static int rename_node(struct fuse *f, fuse_ino_t olddir, const char *oldname, fuse_ino_t newdir,
		       const char *newname, int hide)
{
	(void) f;
	(void) olddir;
	(void) oldname;
	(void) newdir;
	(void) newname;
	(void) hide;
	return 0;
}

static int exchange_node(struct fuse *f, fuse_ino_t olddir, const char *oldname, fuse_ino_t newdir,
			 const char *newname)
{
	(void) f;
	(void) olddir;
	(void) oldname;
	(void) newdir;
	(void) newname;
	return 0;
}

static void reply_err(fuse_req_t req, int err)
{
	(void) req;
	case_replies++;
	case_reply = err;
}

/* No other request waits for a path. */
static void wake_up_queued(struct fuse *f)
{
	(void) f;
}

static void queue_element_wakeup(struct fuse *f, struct lock_queue_element *qe);

/* wait_path() (lib/fuse.c line 1176) sleeps until queue_element_wakeup() has locked the paths.
   The library calls that function each time another request gives its locks back. In the case no
   other request holds a lock, so every such try starts from the same locks and ends the same way:
   one try that does not lock the paths means that none will, and the request waits for good. */
static int wait_path(struct fuse *f, struct lock_queue_element *qe)
{
	qe->done = false;
	queue_element_wakeup(f, qe);
	if (!qe->done) {
		case_stuck = 1;
		return -EDEADLK;
	}
	return qe->err;
}
