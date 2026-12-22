#!/bin/bash
# Run one command inside bubblewrap, for the fresh test of the taste filter (t/taste_fresh.py).
#
#   taste_sandbox.sh [--ro SRC DST]... [--rw SRC DST]... [--proxy PORT] [--seconds N] -- COMMAND...
#
# The command sees /usr and /etc read only, a private /proc, /dev and /tmp, the folders named by --ro and --rw, and no network. The
# environment is cleared, so no secret reaches it. N is the time limit in seconds (default 1800).
#
# --proxy PORT lets the command reach one model server and nothing else. Outside the sandbox, socat listens on a socket in a new
# `mktemp -d /tmp/taste.XXXXXX` folder (a short path, since a unix socket path holds about 100 bytes; the folder is removed at exit) and
# forwards to 127.0.0.1:PORT; that socket is bound into the sandbox at /proxy.sock, and inside, a second socat listens on 127.0.0.1:PORT
# and forwards to /proxy.sock. The model's key stays with the server outside; this script never passes one in.
#
# Run it in WSL (it needs bwrap and, for --proxy, socat). Checked on 2026-12-17: inside, /mnt does not exist and a connection to
# 1.1.1.1:443 fails with ENETUNREACH; gcc with AddressSanitizer and cbmc 6.11.0 work.
#
# Source: bubblewrap, https://github.com/containers/bubblewrap
# INVENTED: the choice of what to bind and what to leave out, and the socket pair for the proxy.
set -u

usage() {
    echo "usage: taste_sandbox.sh [--ro SRC DST]... [--rw SRC DST]... [--proxy PORT] [--seconds N] -- COMMAND..." >&2
    exit 64
}

seconds=1800
binds=()
proxy_port=""
proxy_dir=""
proxy_sock=""
while [ $# -gt 0 ]; do
    case "$1" in
        --ro) [ $# -ge 3 ] || usage; binds+=(--ro-bind "$2" "$3"); shift 3 ;;
        --rw) [ $# -ge 3 ] || usage; binds+=(--bind "$2" "$3"); shift 3 ;;
        --proxy) [ $# -ge 2 ] || usage; proxy_port="$2"; shift 2 ;;
        --seconds) [ $# -ge 2 ] || usage; seconds="$2"; shift 2 ;;
        --) shift; break ;;
        *) usage ;;
    esac
done
[ $# -gt 0 ] || usage
case "$seconds" in ''|*[!0-9]*) usage ;; esac

socat_pid=""
cleanup() {
    if [ -n "$socat_pid" ]; then
        kill "$socat_pid" 2>/dev/null
        wait "$socat_pid" 2>/dev/null
    fi
    if [ -n "$proxy_dir" ]; then
        rm -rf "$proxy_dir"
    fi
}
trap cleanup EXIT

if [ -n "$proxy_port" ]; then
    case "$proxy_port" in ''|*[!0-9]*) usage ;; esac
    proxy_dir=$(mktemp -d /tmp/taste.XXXXXX) || exit 70
    proxy_sock="$proxy_dir/proxy.sock"
    socat UNIX-LISTEN:"$proxy_sock",fork TCP:127.0.0.1:"$proxy_port" &
    socat_pid=$!
    for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
        [ -S "$proxy_sock" ] && break
        sleep 0.1
    done
    [ -S "$proxy_sock" ] || { echo "taste_sandbox.sh: socat did not make $proxy_sock" >&2; exit 70; }
    binds+=(--bind "$proxy_sock" /proxy.sock)
    set -- sh -c "socat TCP-LISTEN:$proxy_port,bind=127.0.0.1,fork,reuseaddr UNIX-CONNECT:/proxy.sock & sleep 0.3; exec \"\$@\"" sh "$@"
fi

timeout "$seconds" bwrap --unshare-all --die-with-parent --new-session --clearenv \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/sbin /sbin \
    --ro-bind /etc /etc --proc /proc --dev /dev --tmpfs /tmp \
    "${binds[@]}" "$@"
status=$?
exit "$status"
