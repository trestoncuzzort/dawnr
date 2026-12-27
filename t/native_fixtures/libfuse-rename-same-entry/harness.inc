    /* A mounted file system in which the kernel has looked up three entries: "a" (node 2), "b"
       (node 3) and "c" (node 4). `shape` says where they hang: "a" in the root; "b" in the root or
       in "a"; "c" in the root, in "a" or in "b". Nothing is locked: no other request is under way.
       Then one RENAME request arrives: the entry `oldname` of directory `olddir` to the entry
       `newname` of directory `newdir`. The name "d" is an entry that no lookup has made a node
       for. */
    static const char *const names[4] = {"a", "b", "c", "d"};
    fuse_ino_t od = (fuse_ino_t) (olddir & 3u) + 1;
    fuse_ino_t nd = (fuse_ino_t) (newdir & 3u) + 1;
    const char *on = names[oldname & 3u];
    const char *nn = names[newname & 3u];
    struct node *source;
    struct node *target;
    unsigned i;
    unsigned locked = 0;

    for (i = 1; i <= CASE_LAST_NODE; i++) {
        case_node[i].nodeid = i;
        case_node[i].name = case_name[i];
        case_node[i].parent = &case_node[1];
        case_node[i].treelock = 0;
    }
    case_node[1].parent = NULL;
    if (shape & 1u)
        case_node[3].parent = &case_node[2];
    if (((shape >> 1) % 3u) != 0)
        case_node[4].parent = &case_node[1 + ((shape >> 1) % 3u)];

    case_fuse.conf.debug = 0;
    case_fuse.conf.hard_remove = (options >> 2) & 1u;
    case_fuse.fs = NULL;
    case_fuse.lockq = NULL;
    case_is_open = (options >> 1) & 1u;
    case_fs_result = (options & 8u) ? -EIO : 0;
    case_fs_calls = 0;
    case_replies = 0;
    case_reply = 0;
    case_stuck = 0;

    /* What the kernel does before it sends RENAME (do_renameat2() and lock_rename() in fs/namei.c):
       it looks the source up, so the source has a node; it answers EINVAL itself when the source
       is the target's directory or a directory above it; and ENOTEMPTY when the target is the
       source's directory or a directory above it. */
    source = lookup_node(&case_fuse, od, on);
    target = lookup_node(&case_fuse, nd, nn);
    __CPROVER_assume(source != NULL);
    __CPROVER_assume(!case_on_the_way_up(source, nd));
    __CPROVER_assume(target == NULL || !case_on_the_way_up(target, od));

    fuse_lib_rename(NULL, od, on, nd, nn, (options & 1u) ? RENAME_EXCHANGE : 0);

    /* The request has its answer without waiting for a lock that it holds itself. */
    __CPROVER_assert(!case_stuck, "rename.does_not_wait_for_its_own_lock");
    __CPROVER_assert(case_replies == 1, "rename.is_answered_once");
    for (i = 1; i <= CASE_LAST_NODE; i++)
        if (case_node[i].treelock != 0)
            locked++;
    __CPROVER_assert(locked == 0, "rename.gives_every_lock_back");
    case_stuck = 0;
