#!/bin/sh
# Trust the one public key XCMDB's worker uses (from a shared volume), then run sshd in the foreground.
set -eu
KEY="${AUTHORIZED_KEY_FILE:-/keys/authorized_keys}"
i=0
until [ -s "$KEY" ]; do
  i=$((i + 1)); [ "$i" -gt 60 ] && { echo "no public key at $KEY" >&2; exit 1; }
  sleep 1
done
cp "$KEY" /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
exec /usr/sbin/sshd -D -e
