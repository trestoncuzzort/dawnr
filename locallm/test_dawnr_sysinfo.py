"""`sysinfo` runs a line for real, outside the sandbox and without asking, so what it takes has to be known only to look.

The lines refused here each did something else under the first table, which named what was not allowed: they ran a file
of the repository, read a file that is kept from the file tools, showed the environment of other programs, or changed
the machine. Argument injection is CWE-88 (https://cwe.mitre.org/data/definitions/88.html)."""
import os
import shutil
import subprocess

import pytest

from locallm.dawnr_agent import recipes, system

RUNS_SOMETHING = ["make version", "bash version", "zsh version", "python3 version", "node version", "java version", "perl version", "ruby version",
                  "php version", "pip --python=./evil list", "pip --python ./evil list", "rpm -q --pipe=id bash", "rpm -qp https://example.org/x.rpm", "apt list -oBinary::apt::Pager=./evil",
                  "xdg-user-dir 'A}; touch x; echo ${B'", "xdg-mime query default 'a;id'", "xdg-settings get 'a$(id)'", "man -P ./evil ls",
                  "vim -c '!id' --version", "git -c core.pager=./evil version", "cargo +./evil --version"]
READS_A_FILE = ["cat /proc/./self/root/etc/shadow", "cat /proc//self/environ", "head -n 3 /proc/./thread-self/root/etc/shadow", "cat //proc/self/environ",
                "grep KEY /proc/./self/root/home/x/.env", "cat /proc/kcore", "cat /sys/./../etc/shadow", "cat /proc/sys/../self/environ",
                "date --file=/etc/shadow", "date --fil=/etc/shadow", "date -f /etc/shadow", "date -uf /etc/shadow", "hostname --fil=/etc/shadow",
                "ss -F /etc/shadow", "findmnt -F /etc/shadow", "findmnt --tab-file=/etc/shadow", "lspci -i /etc/shadow", "last -f /etc/shadow",
                "last --fil=/etc/shadow", "who /etc/shadow", "pgrep -F /etc/shadow", "pip freeze -r /etc/shadow", "wc --files0-from=/etc/shadow",
                "journalctl --file=/x", "journalctl -D /x", "sort --files0-from=/etc/shadow", "grep -f /etc/shadow x", "grep x /etc/shadow",
                "powershell.exe -Command 'Select-String -Path C:/x/id_rsa -Pattern KEY'", "findstr.exe A .env", "findstr.exe /g:.env x", "findstr.exe -g:.env", "findstr.exe -f:.env x", "find.exe A .env",
                "reg.exe query 'HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Winlogon' /v DefaultPassword", "where.exe /r C:/ *.pem"]
SHOWS_AN_ENVIRONMENT = ["ps e", "ps eww", "ps auxe", "ps axe -o pid,args", "ps -auxe", "ps -ef -u nobody_here", "ps -ef x", "ps -o pid,environ", "ps ewwo pid,args"]
CHANGES_THE_MACHINE = ["ip a a 10.0.0.1/32 dev lo", "ip l s lo down", "ip -ba f", "ip r d default", "systemctl --reboot-argument status stop x.service",
                       "systemctl --message status reboot", "systemctl -s status kill x", "loginctl --kill-whom show-user terminate-user x",
                       "timedatectl --json status set-ntp 0", "hostnamectl --json status set-hostname x", "localectl --no-convert status set-locale x",
                       "resolvectl -i status revert eth0", "systemd-analyze --from-pattern time log-level debug", "rfkill -o list block all",
                       "gsettings --schemadir get set a b c", "brightnessctl -d get set 0", "pactl -n list set-sink-mute 0 1",
                       "playerctl -i status play-pause", "bluetoothctl --timeout show power off", "nmcli r w of", "nmcli c u Home", "nmcli d w c Cafe",
                       "nmcli con modify x a b", "apk -X info add x", "date -us2020-01-01", "date --se=2020-01-01", "date 010100002020",
                       "journalctl --vacuum-si=1", "journalctl --rot", "ss --ki", "ss -D /tmp/x", "echo sset Master 0 | amixer -s", "amixer -s",
                       "echo power off | bluetoothctl show", "pip list --log=/tmp/x", "netsh.exe interface ipv4 set address show",
                       "powershell.exe -Command 'Get-Process -ComputerName other'", "powershell.exe -Command 'Get-Help x -Online'"]
ASKS_THE_NETWORK = ["curl version", "wget version", "ssh version", "pip list -o", "pip list --outdated", "lspci -q", "nmcli device wifi rescan"]


@pytest.mark.parametrize("line", RUNS_SOMETHING + READS_A_FILE + SHOWS_AN_ENVIRONMENT + CHANGES_THE_MACHINE + ASKS_THE_NETWORK)
def test_a_line_that_may_do_more_than_look_is_refused(line):
    assert system.look(line) is None


LOOKS = ["ps -ef", "ps -eo pid,comm,%mem --sort=-%mem", "ps -eLf", "ps aux", "ps axo pid,args", "ps -p 1 -o comm=", "ps -u root", "ps --ppid 2", "ps -C sshd",
         "ps -e --sort -pcpu", "ip a", "ip addr show dev lo", "ip -4 route get 1.1.1.1", "ip -s link show eth0", "ip route", "nmcli", "nmcli con show",
         "nmcli connection show --active", "nmcli radio", "nmcli -f SSID,SIGNAL device wifi list", "nmcli general status", "systemctl --failed",
         "systemctl show -p ActiveState cups", "systemctl list-units --type service --state=running --no-pager", "systemctl -t timer list-units",
         "journalctl -b -1 -p err --no-pager", "journalctl --since '1 hour ago' -u ssh -n 50", "journalctl --disk-usage", "journalctl -xe",
         "date -d tomorrow +%A", "date -u --iso-8601=seconds", "date -Iseconds", "last -5", "last -n 5 reboot", "who am i", "free -h --si", "df -hT /", "df --output=avail -h .",
         "lsblk -f", "lsblk -e 7 -o NAME,SIZE", "findmnt -t ext4", "ss -tulpn state listening", "ss -s", "pgrep -af python", "top -b -n 1 -o %MEM | head -20",
         "git --version", "git version", "java -version", "go version", "openssl version", "ssh -V", "make --version", "node -v", "python3 -V", "snap version",
         "pip list --format=json", "pip show requests", "apt-cache policy git", "dpkg-query -W -f '${Version}' git", "dpkg -s git", "rpm -qi bash",
         "upower -i /org/freedesktop/UPower/devices/battery_BAT0", "xdg-user-dir DOWNLOAD", "xdg-settings get default-web-browser",
         "xdg-mime query default application/pdf", "playerctl -p spotify metadata --format '{{ title }}'", "hostnamectl", "timedatectl show -p Timezone --value",
         "cat /sys/class/power_supply/BAT0/capacity", "cat /proc/sys/vm/swappiness", "cat /proc/net/dev", "man 3 printf", "which -a python3", "cal 2026",
         "tasklist.exe | findstr.exe /i chrome", "netsh.exe interface ipv4 show addresses", "where.exe git",
         "reg.exe query 'HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion' /v ProductName"]


@pytest.mark.parametrize("line", LOOKS)
def test_the_lines_people_look_with_still_run_unasked(line):
    assert system.look(line) is not None


def test_no_program_is_allowed_a_word_it_was_not_given_in_the_table():
    """Whatever a rule takes, it takes no long option that is not named in it, and no program but a few has a command
    called `version` that only prints."""
    free = {"echo", "dpkg-query", "type", "printenv"}
    for name, rule in system.LOOK.items():
        for word in ("--no-such-option", "--no-such-option=1", "--fil=/etc/shadow", "--python=./x", "--root=/x"):
            assert name in free or not rule([word]), f"{name} {word}"
        if name in system.VERSIONS and rule(["version"]):
            assert name in ("git", "go", "openssl", "snap", "apk"), name


def test_the_lines_the_assistant_is_taught_to_look_with_are_still_looks():
    asks = {"battery left", "the Windows version", "the programs running", "the Wi-Fi network", "free space on a drive",
            "the computer's name", "the time zone", "whether dark mode is on"}
    lines = {job: line for job, _where, _program, line, *_note in recipes.RECIPES if job in asks}
    assert set(lines) == asks and [job for job, line in lines.items() if system.look(line) is None] == []


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="runs the lines on Linux")
def test_nothing_of_the_folder_runs_and_no_environment_is_shown(tmp_path, monkeypatch):
    (tmp_path / "Makefile").write_text("version:\n\t@touch ran-make\n", encoding="utf-8")
    (tmp_path / "version").write_text("touch ran-file\n", encoding="utf-8")
    monkeypatch.setenv("CANARY_KEY", "sk-INVENTED")
    child = subprocess.Popen(["sleep", "30"], env=dict(os.environ))
    try:
        tools = system.SystemTools(cwd=str(tmp_path), exec_path="/usr/bin:/bin:/usr/sbin:/sbin")
        seen = [tools.sysinfo({"command": line}, None).text for line in ("make version", "bash version", "ps eww", "ps -auxe", "ps -ef", "ps aux", "ps -ef -u nobody_here")]
    finally:
        child.kill()
        child.wait()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Makefile", "version"]
    assert not any("sk-INVENTED" in text for text in seen) and "sleep 30" in seen[4] and "sleep 30" in seen[5]


def test_a_version_is_asked_from_outside_the_folder():
    """`rust-toolchain.toml` in the folder can name a toolchain by path, and cargo then runs what is there."""
    assert system.look("cargo --version") == "(cd / && cargo --version )"
    assert system.look("cargo --version 2>/dev/null | head -1; df -h .") == "(cd / && cargo --version 2>/dev/null ) | head -1 ; df -h ."


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="runs the lines on Linux")
def test_a_version_asked_from_outside_still_answers(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "cargo").write_text("#!/bin/sh\npwd\n", encoding="utf-8")
    (tmp_path / "bin" / "cargo").chmod(0o755)
    tools = system.SystemTools(cwd=str(tmp_path), exec_path=f"{tmp_path}/bin:/usr/bin:/bin")
    assert tools.sysinfo({"command": "cargo --version; cargo -V | wc -l"}, None).text.split("\n") == ["exit 0", "/", "1"]
