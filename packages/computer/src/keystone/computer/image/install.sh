#!/bin/sh
# Makes a Debian or Ubuntu machine a computer an agent can work on: a desktop with a browser and a terminal. The
# container image is made with it, and so is a server you give. Run it there as root:
#   sh install.sh "ssh-ed25519 AAAA... the public key keystone signs in with"
# Two accounts, so that a command can't read the browser's sign-ins: one for the browser and the screen, one for
# commands and files. Neither may become root; what more they may do is up to you.
set -eu
BROWSER_USER=${BROWSER_USER:-keystone-browser} WORK_USER=${WORK_USER:-keystone}
here=$(cd "$(dirname "$0")" && pwd)

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install --yes --no-install-recommends tigervnc-standalone-server openbox xdotool scrot x11-utils xterm \
    pcmanfm mousepad tint2 curl git jq unzip zip fonts-noto-core libatomic1 ca-certificates procps
python3 -c 'import ensurepip' 2>/dev/null || apt-get install --yes --no-install-recommends python3-venv

mkdir -p /opt/keystone
python3 -m venv /opt/keystone/venv
/opt/keystone/venv/bin/pip install --no-cache-dir --require-hashes --only-binary :all: -r "$here/requirements.txt"
PLAYWRIGHT_BROWSERS_PATH=/opt/browsers /opt/keystone/venv/bin/playwright install --with-deps --no-shell chromium
rm -rf /var/lib/apt/lists/*

for user in "$BROWSER_USER" "$WORK_USER"; do
    id "$user" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$user"
    if [ -n "${1:-}" ]; then
        home=$(getent passwd "$user" | cut -d: -f6)
        install -d -o "$user" -g "$user" -m 700 "$home/.ssh"
        grep -qsxF "$1" "$home/.ssh/authorized_keys" || echo "$1" >> "$home/.ssh/authorized_keys"
        chown "$user:$user" "$home/.ssh/authorized_keys" && chmod 600 "$home/.ssh/authorized_keys"
    fi
done
chmod 700 "$(getent passwd "$BROWSER_USER" | cut -d: -f6)"
work=$(getent passwd "$WORK_USER" | cut -d: -f6)
chmod 755 "$work"
install -d -o "$WORK_USER" -g "$WORK_USER" -m 755 "$work/keystone"
install -d -o "$BROWSER_USER" -g "$BROWSER_USER" -m 755 "$work/keystone/Downloads"
