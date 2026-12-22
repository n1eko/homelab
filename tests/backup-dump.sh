#!/bin/sh
set -eu

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# Run the entrypoint with relative output paths and no Docker or SSH access.
sed 's|/backups/|./backups/|g' "$(dirname "$0")/../stacks/homelab/backup/dump.sh" > "$work/dump.sh"
cd "$work"

docker() {
  if [ "$2" = schassis-db ]; then
    case "$scenario" in
      empty) return 0 ;;
      partial) echo partial; return 1 ;;
    esac
  fi
  echo "$2"
}

ssh() { echo remote; }

mv() {
  if [ "$scenario" = rename ] && [ "$2" = ./backups/homelab/schassis.sql ]; then
    return 1
  fi
  command mv "$@"
}

check() {
  scenario=$1
  mkdir "$scenario"
  cd "$scenario"
  mkdir -p backups/homelab metrics
  sql=./backups/homelab/schassis.sql
  if [ "$scenario" = directory ]; then
    mkdir "$sql"
  else
    echo previous > "$sql"
  fi
  cat > metrics/backup.prom <<'PROM'
backup_dump_last_success_timestamp_seconds{target="schassis_pg"} 1700000000
PROM
  result=0
  (set +e; BACKUP_METRICS_DIR=./metrics . ../dump.sh) > log || result=$?

  if [ "$scenario" = success ]; then
    [ "$result" = 0 ] && grep -qF " ok   $sql (" log &&
      [ "$(cat "$sql")" = schassis-db ] &&
      grep -qxF 'backup_dump_success{target="schassis_pg"} 1' metrics/backup.prom &&
      ! grep -qxF 'backup_dump_last_success_timestamp_seconds{target="schassis_pg"} 1700000000' metrics/backup.prom &&
      awk '$1 == "backup_dump_size_bytes{target=\"schassis_pg\"}" { ok = ($2 > 0) } END { exit !ok }' metrics/backup.prom || return 1
  else
    [ "$result" = 1 ] && grep -qF " FAIL $sql" log &&
      ! grep -qF " ok   $sql " log &&
      grep -qxF 'backup_dump_success{target="schassis_pg"} 0' metrics/backup.prom &&
      grep -qxF 'backup_dump_last_success_timestamp_seconds{target="schassis_pg"} 1700000000' metrics/backup.prom || return 1
    if [ "$scenario" = directory ]; then
      [ -d "$sql" ] && [ ! -e "$sql/schassis.sql.tmp" ] || return 1
    else
      [ "$(cat "$sql")" = previous ] || return 1
    fi
  fi
  [ ! -e "$sql.tmp" ] &&
    [ ! -e metrics/backup.prom.tmp ] &&
    [ "$(cat backups/homelab/komodo-mongo.archive)" = komodo-mongo-1 ] &&
    [ "$(cat backups/oracle-1/dumps.tar)" = remote ] &&
    grep -qxF 'backup_dump_success{target="komodo_mongo"} 1' metrics/backup.prom &&
    grep -qxF 'backup_dump_success{target="oracle1_tar"} 1' metrics/backup.prom
}

failed=0
for scenario in success partial empty rename directory; do
  if (check "$scenario"); then
    echo "PASS: $scenario"
  else
    echo "FAIL: $scenario" >&2
    failed=1
  fi
done
exit "$failed"
