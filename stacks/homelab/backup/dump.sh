#!/bin/sh
# Runs at 01:30 UTC; Kopia snapshots /mnt/backups at 02:30 UTC.
# Dumps are uncompressed on purpose: Kopia compresses and deduplicates them across days.
set -u
status=0
SSH="ssh -T -i /ssh/id_ed25519 -o UserKnownHostsFile=/ssh/known_hosts -o BatchMode=yes"

# Replace the previous dump only after the producer succeeds with nonempty output.
dump() {
  out=$1; shift
  if mkdir -p "$(dirname "$out")" &&
     [ ! -d "$out" ] &&
     "$@" > "$out.tmp" &&
     [ -s "$out.tmp" ] &&
     mv "$out.tmp" "$out"; then
    echo "$(date -Iseconds) ok   $out ($(du -h "$out" | cut -f1))"
  else
    rm -f "$out.tmp"
    echo "$(date -Iseconds) FAIL $out"
    status=1
  fi
}

dump /backups/homelab/schassis.sql docker exec schassis-db sh -c 'pg_dumpall -U "$POSTGRES_USER" --globals-only && pg_dump -U "$POSTGRES_USER" -d postgres --exclude-schema=dgt'
# Komodo's database holds every stack secret (Komodo variables). See README.md to restore it.
dump /backups/homelab/komodo-mongo.archive docker exec komodo-mongo-1 sh -c 'mongodump --archive --quiet -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin'
# The remote side ignores the command and runs its forced dump script (see remote/).
dump /backups/oracle-1/dumps.tar $SSH ubuntu@100.114.66.100

exit $status
