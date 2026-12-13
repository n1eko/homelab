# backup

`dump.sh` runs nightly at 01:30 UTC and writes consistent database dumps to `/mnt/backups`,
which Kopia snapshots at 02:30 UTC (see `../kopia`).

| Dump | Source |
|------|--------|
| `homelab/schassis.sql` | schassis Postgres (globals + `postgres` DB excluding `dgt`) |
| `homelab/komodo-mongo.archive` | Komodo's MongoDB: resources, users and every secret variable |
| `oracle-1/dumps.tar` | Vaultwarden (SQLite + files), schassis MongoDB and Budget Tracker Postgres, via `remote/oracle-1-dump.sh` |

The script logs `ok` only after a successful command produces a nonempty file and the
file is moved into place. On failure it logs `FAIL`, keeps the previous dump, and
continues with the remaining sources. It exits with status 1 if any dump failed.
A file in the next Kopia snapshot may therefore be from an earlier run.

Run `sh tests/backup-dump.sh` from the repository root to test these cases without Docker or SSH.

The remote scripts are installed on each Oracle host as `/usr/local/bin/backup-dump`, the forced
command of the backup SSH key (`/mnt/docker/backup/ssh` on homelab).

## Restoring Komodo

The Kopia repository is encrypted with `KOPIA_REPOSITORY_PASSWORD`, which is itself a Komodo
variable. Keep a copy of it in a password manager: without it, the dump below can't be read.

1. Restore `homelab/komodo-mongo.archive` from Kopia to the homelab host.
2. Start Komodo's MongoDB (with its original root credentials) and stop Komodo core.
3. Load the archive, replacing what is there:
   ```sh
   docker exec -i komodo-mongo-1 sh -c 'mongorestore --archive --drop -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin' < komodo-mongo.archive
   ```
4. Start Komodo core and check that stacks and variables are back.
