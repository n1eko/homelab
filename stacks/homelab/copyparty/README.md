# Temporary file downloads

Open http://100.82.54.76:3923 over Tailscale. Sign in as `owner` with
the Komodo secret `COPYPARTY_PASSWORD`. Never use the owner password publicly.

1. Select **one file** under Movies or TV, then click **Share**. Leave the key random.
2. Select read only, enter a unique random password and set expiry to **48 hours**
   (2,880 minutes). Copy the generated HTTPS file link. Send the password separately.
3. The recipient opens the link, enters `guest` as the username and the share
   password when prompted. Use a separate link and password per file.
4. Revoke a link in the private shares list. Revocation and expiry apply to new
   requests, including resumed downloads, not already open transfers.

The public host only routes GET/HEAD requests for individual files. ForwardAuth
checks the read-only Copyparty v2 share database for password presence, a single
file, read-only permissions and a lifetime of at most 48 hours. Copyparty verifies
the password and filename. Links to folders, links with query strings and links
without a password or expiry will not work publicly, even if the private UI
created them. The policy fails closed if the share schema changes.

Set the secret to a random hex string before deployment. Both services run
as UID 1000. Keep the state volume across updates. Before upgrading Copyparty
or Traefik, run `bash tests/copyparty.sh` from the repository root with Docker
Compose, Python 3, PyYAML, curl and OpenSSL. The test uses disposable data.
