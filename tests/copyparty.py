"""Run against an isolated Compose deployment with synthetic media only."""
import base64
import json
import os
import secrets
import urllib.error
import urllib.request
from urllib.parse import urlsplit


def request(base, path, password="", body=None, headers=None, method=None):
    req = urllib.request.Request(base + path, data=body, method=method, headers=headers or {})
    if password:
        token = base64.b64encode(("user:" + password).encode()).decode()
        req.add_header("Authorization", "Basic " + token)
    try:
        return urllib.request.urlopen(req, timeout=10)
    except urllib.error.HTTPError as error:
        return error


private = os.environ["PRIVATE"]
public = os.environ["PUBLIC"]
owner = os.environ["OWNER"]
password = secrets.token_urlsafe(18)
assert request(private, "/movies/test.txt").status in (401, 403, 404)
assert request(private, "/movies/test.txt", owner).read() == b"example"
share = dict(k=secrets.token_urlsafe(18), vp=["/movies/test.txt"], pw=password,
             exp=2880, perms=["read"])
result = request(private, "/?share", owner, json.dumps(share).encode(),
                 {"Content-Type": "text/plain", "Origin": private})
assert result.status == 201, result.status
link = result.read().decode().split("created share: ")[1].strip()
assert link.startswith("https://share.n1eko.com/s/")
path = urlsplit(link).path
with open(os.environ["CHECK_PATH"], "w") as out:
    out.write(path)
anonymous = request(public, path, headers={"Sec-Fetch-Site": "none", "User-Agent": "Mozilla/5.0"})
assert anonymous.status == 401 and "Basic" in anonymous.headers["WWW-Authenticate"]
assert request(public, path, "wrong").status in (401, 403)
assert request(public, path, password).read() == b"example"
assert request(public, path + "?ls", password).status == 403
assert request(public, "/", owner).status == 404
assert request(public, path, password, b"blocked").status == 404
partial = request(public, path, password, headers={"Range": "bytes=1-3"})
assert partial.status == 206 and partial.headers["Content-Range"] == "bytes 1-3/7"
assert partial.read() == b"xam"
head = request(public, path, password, method="HEAD")
assert head.status == 200 and not head.read()
for suffix in ("%3fls", "/../other.txt", "%2f..%2fother.txt"):
    assert request(public, path + suffix, password).status in (400, 403, 404)
assert request(public, path.replace("test.txt", "other.txt"), password).status in (403, 404)
assert request(public, "/movies/test.txt", password).status in (401, 403, 404)
print("Share challenge, download, range and file isolation passed")
for duration, protected in ((4320, True), (2880, False), (4320, False), (0, False),
                            (1, False), (525600, False), (0, True)):
    secret = secrets.token_urlsafe(18) if protected else ""
    candidate = dict(share, k=secrets.token_urlsafe(18), pw=secret, exp=duration)
    response = request(private, "/?share", owner, json.dumps(candidate).encode(),
                       {"Content-Type": "text/plain", "Origin": private})
    assert response.status == 201, response.status
    target = "/s/" + candidate["k"] + "/test.txt"
    if protected:
        assert request(public, target).status == 401
    download = request(public, target, secret)
    assert download.status == 200 and download.read() == b"example", download.status
    assert request(public, target.replace("test.txt", "other.txt"), secret).status in (401, 403, 404)
print("Optional passwords and custom or unlimited lifetime passed")
for fields in ({"exp": -1}, {"vp": ["/movies/"]},
               {"vp": ["/movies/test.txt", "/movies/other.txt"]}):
    invalid = dict(share, k=secrets.token_urlsafe(18))
    invalid.update(fields)
    response = request(private, "/?share", owner, json.dumps(invalid).encode(),
                       {"Content-Type": "text/plain", "Origin": private})
    assert response.status == 201, response.status
    assert request(public, "/s/" + invalid["k"] + "/test.txt", password,
                   headers={"X-Forwarded-Uri": path}).status == 403
print("Public policy rejected expired, folder and multi-file shares")
