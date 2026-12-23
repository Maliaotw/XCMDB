#!/bin/sh
# Trust the one public key XCMDB's worker uses (from a shared volume), start the agent if this host
# has credentials (XCMDB_CREDENTIALS), then run sshd in the foreground.
set -eu
KEY="${AUTHORIZED_KEY_FILE:-/keys/authorized_keys}"
i=0
until [ -s "$KEY" ]; do
  i=$((i + 1)); [ "$i" -gt 60 ] && { echo "no public key at $KEY" >&2; exit 1; }
  sleep 1
done
cp "$KEY" /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys

if [ -n "${XCMDB_CREDENTIALS:-}" ]; then
  # The agent waits for its key file (seed_demo writes it), and restarts if it ever exits.
  (
    cd /opt/xcmdb-agent
    while true; do
      python3 -m xcmdb_agent --wait-credentials 600 || true
      sleep 5
    done
  ) &
fi
exec /usr/sbin/sshd -D -e
