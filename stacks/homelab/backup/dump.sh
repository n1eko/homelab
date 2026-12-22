#!/bin/sh
# Runs at 01:30 UTC; Kopia snapshots /mnt/backups at 02:30 UTC.
# Dumps are uncompressed on purpose: Kopia compresses and deduplicates them across days.
set -u
status=0
SSH="ssh -T -i /ssh/id_ed25519 -o UserKnownHostsFile=/ssh/known_hosts -o BatchMode=yes"
METRICS_DIR="${BACKUP_METRICS_DIR:-/metrics}"
METRICS_FILE="$METRICS_DIR/backup.prom"
TMP_METRICS=$(mktemp -d)

m_success="$TMP_METRICS/success"
m_last_ok="$TMP_METRICS/last_ok"
m_size="$TMP_METRICS/size"
m_dur="$TMP_METRICS/dur"
: > "$m_success"
: > "$m_last_ok"
: > "$m_size"
: > "$m_dur"

prev_last_ok() {
  t=$1
  [ -f "$METRICS_FILE" ] || return 0
  awk -v pat="backup_dump_last_success_timestamp_seconds{target=\"$t\"}" '$1 == pat { print $2; exit }' "$METRICS_FILE"
}

# Replace the previous dump only after the producer succeeds with nonempty output.
dump() {
  target=$1; out=$2; shift 2
  start_ts=$(date +%s)
  if mkdir -p "$(dirname "$out")" &&
     [ ! -d "$out" ] &&
     "$@" > "$out.tmp" &&
     [ -s "$out.tmp" ] &&
     mv "$out.tmp" "$out"; then
    end_ts=$(date +%s)
    dur=$((end_ts - start_ts))
    size=$(wc -c < "$out" | tr -d ' ')
    echo "$(date -Iseconds) ok   $out ($(du -h "$out" | cut -f1))"
    printf 'backup_dump_success{target="%s"} 1\n' "$target" >> "$m_success"
    printf 'backup_dump_last_success_timestamp_seconds{target="%s"} %s\n' "$target" "$end_ts" >> "$m_last_ok"
    printf 'backup_dump_size_bytes{target="%s"} %s\n' "$target" "$size" >> "$m_size"
    printf 'backup_dump_duration_seconds{target="%s"} %s\n' "$target" "$dur" >> "$m_dur"
  else
    rm -f "$out.tmp"
    end_ts=$(date +%s)
    dur=$((end_ts - start_ts))
    size=0
    if [ -f "$out" ]; then
      size=$(wc -c < "$out" | tr -d ' ')
    fi
    last_ok=$(prev_last_ok "$target")
    echo "$(date -Iseconds) FAIL $out"
    printf 'backup_dump_success{target="%s"} 0\n' "$target" >> "$m_success"
    if [ -n "$last_ok" ]; then
      printf 'backup_dump_last_success_timestamp_seconds{target="%s"} %s\n' "$target" "$last_ok" >> "$m_last_ok"
    fi
    printf 'backup_dump_size_bytes{target="%s"} %s\n' "$target" "$size" >> "$m_size"
    printf 'backup_dump_duration_seconds{target="%s"} %s\n' "$target" "$dur" >> "$m_dur"
    status=1
  fi
}

dump schassis_pg /backups/homelab/schassis.sql docker exec schassis-db sh -c 'pg_dumpall -U "$POSTGRES_USER" --globals-only && pg_dump -U "$POSTGRES_USER" -d postgres --exclude-schema=dgt'
# Komodo's database holds every stack secret (Komodo variables). See README.md to restore it.
dump komodo_mongo /backups/homelab/komodo-mongo.archive docker exec komodo-mongo-1 sh -c 'mongodump --archive --quiet -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin'
# The remote side ignores the command and runs its forced dump script (see remote/).
dump oracle1_tar /backups/oracle-1/dumps.tar $SSH ubuntu@100.114.66.100

if [ -d "$METRICS_DIR" ]; then
  {
    printf '# HELP backup_dump_success Whether the latest backup dump succeeded (1) or failed (0).\n'
    printf '# TYPE backup_dump_success gauge\n'
    cat "$m_success"
    printf '# HELP backup_dump_last_success_timestamp_seconds Unix timestamp of the latest successful backup dump.\n'
    printf '# TYPE backup_dump_last_success_timestamp_seconds gauge\n'
    cat "$m_last_ok"
    printf '# HELP backup_dump_size_bytes Size in bytes of the backup dump file on disk.\n'
    printf '# TYPE backup_dump_size_bytes gauge\n'
    cat "$m_size"
    printf '# HELP backup_dump_duration_seconds Duration in seconds of the latest backup dump attempt.\n'
    printf '# TYPE backup_dump_duration_seconds gauge\n'
    cat "$m_dur"
  } > "$METRICS_FILE.tmp" && mv "$METRICS_FILE.tmp" "$METRICS_FILE"
fi

rm -rf "$TMP_METRICS"
exit $status
