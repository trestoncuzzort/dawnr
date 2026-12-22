#!/bin/bash
# Lets bubblewrap create its namespaces on Ubuntu 23.10 and later, which restrict unprivileged user namespaces with
# AppArmor and grant them per program through a profile with `userns,`
# (ubuntu.com/blog/ubuntu-23-10-restricted-unprivileged-user-namespaces). dawnr runs model-written Python only inside
# bubblewrap (t/py_sandbox.py). Run once, as root: sudo bash t/apparmor-bwrap.sh
# Ubuntu's own bwrap profile is used where the apparmor package ships it (enabled by default from 26.04); otherwise
# a profile that adds `userns,` for /usr/bin/bwrap alone, in the form of Ubuntu's example.
set -eu
[ "$(id -u)" = 0 ] || { echo "run as root: sudo bash $0" >&2; exit 1; }
if [ -e /etc/apparmor.d/bwrap-userns-restrict ]; then
  echo "Ubuntu's bwrap profile is already in /etc/apparmor.d"
elif [ -e /usr/share/apparmor/extra-profiles/bwrap-userns-restrict ]; then
  cp /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/
  apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict
  echo "enabled Ubuntu's bwrap profile (bwrap-userns-restrict)"
else
  cat > /etc/apparmor.d/bwrap <<'PROFILE'
abi <abi/4.0>,
include <tunables/global>

profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
  include if exists <local/bwrap>
}
PROFILE
  apparmor_parser -r /etc/apparmor.d/bwrap
  echo "added /etc/apparmor.d/bwrap (userns for /usr/bin/bwrap)"
fi

# The native C gate runs each job as a service of the user's own systemd, with a private folder that systemd mounts in
# a user namespace (t/native_run.py `job`). From systemd 255 on, systemd-executor does that mount, and without a
# profile of its own Ubuntu denies it every capability there. This gives that one program the same `userns,`.
executor=/usr/lib/systemd/systemd-executor
if [ -x "$executor" ]; then
  cat > /etc/apparmor.d/dawnr-systemd-executor <<'PROFILE'
abi <abi/4.0>,
include <tunables/global>

profile dawnr-systemd-executor /usr/lib/systemd/systemd-executor flags=(unconfined) {
  userns,
  include if exists <local/dawnr-systemd-executor>
}
PROFILE
  apparmor_parser -r /etc/apparmor.d/dawnr-systemd-executor
  echo "added /etc/apparmor.d/dawnr-systemd-executor (userns for $executor)"
fi

# A machine nobody logs in to, such as a CI runner, has no service manager for the account that runs the gate.
if [ -n "${SUDO_USER:-}" ] && [ "${SUDO_UID:-0}" != 0 ] && [ -d /run/systemd/system ]; then
  loginctl enable-linger "$SUDO_USER"
  systemctl start "user@$SUDO_UID.service"
  echo "the service manager of $SUDO_USER is running, and starts with the machine from now on"
fi
