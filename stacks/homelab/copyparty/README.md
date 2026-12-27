# File downloads

Open http://100.82.54.76:3923 over Tailscale. Sign in as `owner` with
the Komodo secret `COPYPARTY_PASSWORD`. Never use the owner password publicly.

1. Select **one file** under Movies or TV, then click **Share**. Leave the key random.
2. Choose read-only access and any expiry. Zero or blank means no expiry.
   A password is optional. Anyone with a passwordless link can download the file.
3. Copy the HTTPS link. If you set a password, send it separately; recipients
   can enter `guest` as the username and the share password when prompted.
4. Revoke a link in the private shares list. Revocation and expiry apply to new
   requests, including resumed downloads, not already open transfers.

The public host only routes GET/HEAD requests for individual files. ForwardAuth
checks the Copyparty v2 share database for a single file, read-only permissions
and an unexpired or unlimited lifetime. Copyparty verifies the filename and
any configured password. Folders, multi-file shares and query strings are
blocked. The policy fails closed if the share schema changes.

Set the secret to a random hex string before deployment. Both services run
as UID 1000. Keep the state volume across updates. Before upgrading Copyparty
or Traefik, run `bash tests/copyparty.sh` from the repository root with Docker
Compose, Python 3, PyYAML, curl and OpenSSL. The test uses disposable data.
