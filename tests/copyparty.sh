#!/usr/bin/env bash
# Isolate both listeners and replace live media with disposable test files.
set -euo pipefail
tmp=$(mktemp -d)
export COPYPARTY_PASSWORD="$(openssl rand -hex 24)"
export OWNER="$COPYPARTY_PASSWORD"
compose=(docker compose -p "cp-check-$$" -f "$tmp/compose.yaml")
cleanup() {
  "${compose[@]}" down -v --timeout 2 >/dev/null 2>&1 || true
  rm -rf "$tmp"
}
trap cleanup EXIT
mkdir "$tmp"/{movies,tv}
printf example > "$tmp/movies/test.txt"
printf private > "$tmp/movies/other.txt"
cp stacks/homelab/copyparty/{server.conf,policy.py} "$tmp/"
sed -e 's/100.82.54.76:392[345]:/127.0.0.1::/' \
    -e "s|/mnt/tank/media/|$tmp/|g" \
    stacks/homelab/copyparty/compose.yaml > "$tmp/compose.yaml"
python3 - "$tmp" <<'PYTHON'
import sys
from pathlib import Path
import yaml

root = Path(sys.argv[1])
routes = yaml.safe_load(Path("stacks/oracle-1/ingress/dynamic/routes.yml").read_text())["http"]
router = routes["routers"]["copyparty"]
assert router.pop("tls")["certResolver"] == "letsencrypt"
assert router["entryPoints"] == ["websecure"]
router["rule"] = router["rule"].replace("share.n1eko.com", "127.0.0.1")
config = {"routers": {"copyparty": router},
          "middlewares": {k: routes["middlewares"][k] for k in router["middlewares"]},
          "services": {"copyparty": routes["services"]["copyparty"]}}
(root / "routes.yml").write_text(yaml.safe_dump({"http": config})
    .replace("100.82.54.76:3924", "copyparty:3924")
    .replace("100.82.54.76:3925", "share-policy:3925"))
PYTHON
cat > "$tmp/edge.yaml" <<'YAML'
services:
  edge:
    image: traefik:v3.8.1
    command: ["--entrypoints.websecure.address=:443", "--providers.file.filename=/routes.yml"]
    ports: ["127.0.0.1::443"]
    volumes: ["./routes.yml:/routes.yml:ro"]
YAML
compose+=(-f "$tmp/edge.yaml")
"${compose[@]}" up -d
PRIVATE="http://$("${compose[@]}" port copyparty 3923)"
PUBLIC="http://$("${compose[@]}" port edge 443)"
export PRIVATE PUBLIC
curl --retry 6 --retry-all-errors --retry-delay 1 -s -o /dev/null "$PRIVATE/" || {
  "${compose[@]}" logs --tail 12 | sed "s/$OWNER/[redacted]/g"
  exit 1
}
CHECK_PATH="$tmp/path" python3 tests/copyparty.py
# Simulate time passing in the disposable database, not the host clock.
"${compose[@]}" exec -T copyparty python3 - <<'PY'
import sqlite3
with sqlite3.connect("/cfg/shares.db") as db:
    db.execute("UPDATE sh SET t1 = unixepoch() - 1")
PY
test "$(curl -s -o /dev/null -w "%{http_code}" "$PUBLIC$(cat "$tmp/path")")" = 403
