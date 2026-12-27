"""Traefik ForwardAuth: check publication policy, not the visitor's password."""
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def allowed(key):
    # Copyparty share schema v2. Read current state on every request, including revocations.
    with closing(sqlite3.connect("file:/cfg/shares.db?mode=ro", uri=True, timeout=1)) as db:
        return db.execute("""
            SELECT 1 FROM sh
            WHERE k = ? AND length(pw) > 0 AND st = 1 AND pr IN ('r', 'g', 'rg')
              AND t1 > unixepoch() AND t1 - t0 BETWEEN 1 AND 172800
              AND (SELECT v FROM kv WHERE k = 'sver') = 2
        """, (key,)).fetchone() is not None


class Policy(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.headers.get("X-Forwarded-Uri", "")
        match = re.fullmatch(r"/s/([a-zA-Z0-9_-]+)/[^/?#]+", path)
        try:
            status = 204 if match and allowed(match[1]) else 403
        except sqlite3.Error:
            status = 503
        self.send_response_only(status)
        self.end_headers()


ThreadingHTTPServer(("0.0.0.0", 3925), Policy).serve_forever()
