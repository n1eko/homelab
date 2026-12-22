#!/bin/sh
# Exports Kopia snapshot status to a Prometheus textfile collector directory.
set -eu

METRICS_DIR="${BACKUP_METRICS_DIR:-/metrics}"
METRICS_FILE="$METRICS_DIR/kopia.prom"
[ -d "$METRICS_DIR" ] || exit 0

tmp_json=$(mktemp)
tmp_out="$METRICS_FILE.tmp"
trap 'rm -f "$tmp_json" "$tmp_out"' EXIT

if docker exec Kopia kopia snapshot list --all --json > "$tmp_json" 2>/dev/null && [ -s "$tmp_json" ]; then
  {
    printf '# HELP kopia_metrics_scrape_success Whether the latest Kopia CLI metrics scrape succeeded (1) or failed (0).\n'
    printf '# TYPE kopia_metrics_scrape_success gauge\n'
    printf 'kopia_metrics_scrape_success 1\n'

    printf '# HELP kopia_snapshot_last_end_timestamp_seconds Unix timestamp of the latest Kopia snapshot completion per source.\n'
    printf '# TYPE kopia_snapshot_last_end_timestamp_seconds gauge\n'
    jq -r '
      group_by(.source.path)[] |
      (max_by(.endTime)) as $latest |
      ($latest.endTime | sub("\\.[0-9]+Z$"; "Z") | fromdateiso8601) as $ts |
      "kopia_snapshot_last_end_timestamp_seconds{source=\"\($latest.source.path)\"} \($ts)"
    ' "$tmp_json"

    printf '# HELP kopia_snapshot_total_size_bytes Total logical size in bytes of the latest Kopia snapshot per source.\n'
    printf '# TYPE kopia_snapshot_total_size_bytes gauge\n'
    jq -r '
      group_by(.source.path)[] |
      (max_by(.endTime)) as $latest |
      "kopia_snapshot_total_size_bytes{source=\"\($latest.source.path)\"} \($latest.stats.totalSize // 0)"
    ' "$tmp_json"

    printf '# HELP kopia_snapshot_error_count Error count reported by the latest Kopia snapshot per source.\n'
    printf '# TYPE kopia_snapshot_error_count gauge\n'
    jq -r '
      group_by(.source.path)[] |
      (max_by(.endTime)) as $latest |
      "kopia_snapshot_error_count{source=\"\($latest.source.path)\"} \($latest.stats.errorCount // 0)"
    ' "$tmp_json"

    printf '# HELP kopia_snapshot_count Number of retained Kopia snapshots per source.\n'
    printf '# TYPE kopia_snapshot_count gauge\n'
    jq -r '
      group_by(.source.path)[] |
      "kopia_snapshot_count{source=\"\(.[0].source.path)\"} \(length)"
    ' "$tmp_json"
  } > "$tmp_out" && mv "$tmp_out" "$METRICS_FILE"
else
  {
    printf '# HELP kopia_metrics_scrape_success Whether the latest Kopia CLI metrics scrape succeeded (1) or failed (0).\n'
    printf '# TYPE kopia_metrics_scrape_success gauge\n'
    printf 'kopia_metrics_scrape_success 0\n'
  } > "$tmp_out" && mv "$tmp_out" "$METRICS_FILE"
  exit 1
fi
