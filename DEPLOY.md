# Hosting the CDP Champion Selection Tool on your own servers

This guide is for the IT team. It covers what the tool needs, how to install, configure, back up and update it, and what to check for a security review.

## What it is

A small web application used by one person, the CDP Change Lead, plus nominees who open a personal assessment link.

```
 Change Lead and nominees (browser)
            │  HTTPS (your certificate)
            ▼
 Reverse proxy: your existing one, or the optional nginx in docker-compose.yml
            │  HTTP, on the server only
            ▼
 cdp-champion-selection container (one process, port 8000)
            │                              │
            ▼                              ▼
 Volume /var/data                 AI service set by CDP_AI_PROVIDER:
   database (SQLite)                your own model server, your Azure OpenAI
   uploaded CVs                     resource, or OpenAI / Anthropic
   optional daily backups
```

- **One container, one process.** Data is in SQLite and the daily jobs run inside the process, so run **one instance only** (no load-balanced copies).
- **Outbound traffic:** only to the AI service you configure. With `openai_compatible` (a model inside your network) or your own Azure tenant, evidence stays within your organisation's infrastructure. The tool sends no email, no telemetry, and loads nothing from the internet: fonts and game assets are bundled.
- **Inbound traffic:** HTTPS to the reverse proxy. Nominees must be able to reach the address in `CDP_BASE_URL` from wherever they open their link, such as the internal network, a VPN or a government network.

## Requirements

| | |
|---|---|
| Server | Linux x86-64 VM or server, with Docker 24+ and the Compose plugin. Windows Server can run it with Docker (Linux containers) or without Docker, see the end of this guide |
| Size | 2 vCPU, 2 GB RAM, 10 GB disk. The image is about 300 MB; each CV adds 0.1–2 MB |
| Name and certificate | An internal DNS name, e.g. `champions.your-organisation.gov`, and a TLS certificate for it |
| AI | An approved AI endpoint (see *Choosing the AI* in README.md). Without one the tool refuses to start in production |

## Install with Docker (recommended)

1. **Get the code** onto the server (git clone, or a copy of the repository's `v2` branch).
2. **Create the settings file**:
   ```bash
   cp deploy/cdp.env.example deploy/cdp.env
   chmod 600 deploy/cdp.env
   ```
   Fill in at least `CDP_BASE_URL`, `CDP_LEAD_PASSWORD`, `CDP_SECRET_KEY` (e.g. `openssl rand -hex 32`) and the AI settings. Every setting is explained in the file.
3. **Build and start**:
   ```bash
   docker compose up -d --build
   ```
   If your network inspects TLS, the build needs your corporate CA to download Python packages. Pass it for that step only; it is not stored in the image:
   ```bash
   docker build --secret id=pip_ca,src=/path/to/corporate-ca.pem -t cdp-champion-selection . && docker compose up -d --no-build
   ```
4. **Put it behind HTTPS.** Point your reverse proxy at `http://127.0.0.1:8000` on this server. Allow uploads of up to 100 MB (bulk CV upload), forward `X-Forwarded-For` and `X-Forwarded-Proto`, and allow read timeouts of 300 s. `deploy/nginx/cdp.conf` is a working example. With no reverse proxy, use the bundled one: copy your certificate to `deploy/nginx/certs/fullchain.pem` and `privkey.pem`, set `server_name` in `deploy/nginx/cdp.conf`, then run `docker compose --profile proxy up -d`.
5. **Check it.** `curl http://127.0.0.1:8000/healthz` returns `{"status":"ok","setup_complete":true}`. If `setup_complete` is false, open the site: until the settings are complete it shows only a *Setup incomplete* page listing what is missing. Then sign in at `CDP_BASE_URL` with `CDP_LEAD_PASSWORD`. **Settings → Service** shows which AI is in use.

### Servers without internet access

Build the image on a machine that has internet access and copy one file across:

```bash
deploy/offline-image.sh 1.0          # writes cdp-champion-selection-1.0.tar.gz and a .sha256 file
# on the server:
sha256sum -c cdp-champion-selection-1.0.tar.gz.sha256
docker load -i cdp-champion-selection-1.0.tar.gz
CDP_VERSION=1.0 docker compose up -d --no-build
```

The server also needs the repository's `docker-compose.yml` and `deploy/` folder. For TLS inspection on the build machine: `PIP_CA_FILE=/path/to/corporate-ca.pem deploy/offline-image.sh 1.0`.

## Configuration

All settings are environment variables, kept in `deploy/cdp.env` (see `deploy/cdp.env.example`). The image fixes `CDP_ENV=production`, the data paths under `/var/data`, and the daily jobs (`CDP_JOBS_EVERY_HOURS=24`). In production the tool refuses to run until these are valid:

- `CDP_BASE_URL`: the https address people open
- `CDP_LEAD_PASSWORD`: 10+ characters
- `CDP_SECRET_KEY`: signs sessions and links
- a working AI configuration

Changes take effect after `docker compose up -d` (which recreates the container). Data is not affected.

## Backups and restore

Everything the tool stores is in the `cdp-data` volume: the database and the uploaded CVs.

- **Built in:** set `CDP_BACKUP_DIR=/var/data/backups` and the tool writes a daily backup (keeping `CDP_BACKUP_KEEP`, default 14). Copy that folder off the server with your normal backup tooling.
- **On demand** (safe while the tool runs):
  ```bash
  docker exec cdp-champion-selection python -m app.backup
  docker cp cdp-champion-selection:/var/data/backups ./cdp-backups
  ```
- **Volume snapshots** of `cdp-data` also work. Take them from a stopped container, or use the backup command, because the database may be mid-write.
- **Restore:**
  ```bash
  docker compose stop cdp
  docker compose run --rm cdp python -m app.backup --restore /var/data/backups/cdp-backup-<time>.tar.gz --yes
  docker compose up -d
  ```
  The replaced data is kept beside it (`*.before-restore-<time>`) until you delete it. To restore an archive from outside the volume, copy it in first, e.g. `docker cp file.tar.gz cdp-champion-selection:/var/data/backups/`.

Backups contain personal data: CVs, answers and decisions. Store and encrypt them like the live data.

## Updating

```bash
docker exec cdp-champion-selection python -m app.backup     # first, always
git pull                                                    # or copy the new version
docker compose up -d --build                                # or load a new offline image
```

The database is upgraded automatically on start. Check `/healthz` and sign in afterwards.

## Monitoring and logs

- **Health:** `GET /healthz` returns 200 while the tool and its database respond (it works even before setup is complete). Docker also runs this check itself (`docker ps` shows `healthy`).
- **Logs:** `docker logs cdp-champion-selection`. Logs are rotated (10 MB × 5). Setup problems and AI errors appear here.
- **Audit:** every import, AI rating, override, link, assessment, decision and settings change is recorded in the tool's **Audit trail** page.

## Security review notes

- **Access:** one Change Lead account (password from `CDP_LEAD_PASSWORD`, rate-limited sign-in, 12-hour sessions). Nominees only reach their own assessment, through a personal link: a long random token, stored only in hashed form, that expires and can be revoked. All forms are CSRF-protected. Cookies are `HttpOnly`, `SameSite=Lax`, and `Secure` when `CDP_BASE_URL` is https.
- **Container:** runs as an unprivileged user (uid 10001) with a read-only filesystem, all Linux capabilities dropped and `no-new-privileges`. It writes only to `/var/data`. By default the port is bound to `127.0.0.1`, so only the reverse proxy reaches it.
- **Data at rest:** the database and CVs are plain files in the volume. Use encrypted storage (e.g. LUKS or an encrypted VM disk), as for other personal data.
- **AI processing:** before evidence is sent to the AI, names, emails, phone numbers and links are removed. Candidate text is treated as data, never as instructions. **Settings → Service** states where evidence is sent.
- **Retention:** CVs of closed records are deleted after the retention period (default 365 days, set in Settings). Each nominee's documents can be deleted individually, and an initiative's data can be deleted in full.
- **Secrets:** keep `deploy/cdp.env` readable by administrators only (`chmod 600`). It is excluded from git.

## Without Docker

On Linux with Python 3.12, using the systemd unit in `deploy/systemd/`:

```bash
sudo useradd --system --home /opt/cdp-champion-selection --shell /usr/sbin/nologin cdp
sudo mkdir -p /opt/cdp-champion-selection /var/lib/cdp-champion-selection /etc/cdp-champion-selection
sudo cp -r app requirements.txt /opt/cdp-champion-selection/
sudo python3.12 -m venv /opt/cdp-champion-selection/.venv
sudo /opt/cdp-champion-selection/.venv/bin/pip install -r /opt/cdp-champion-selection/requirements.txt
sudo cp deploy/cdp.env.example /etc/cdp-champion-selection/cdp.env      # then fill it in
sudo chmod 600 /etc/cdp-champion-selection/cdp.env
sudo chown -R cdp:cdp /var/lib/cdp-champion-selection
sudo cp deploy/systemd/cdp-champion-selection.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now cdp-champion-selection
```

Then put your reverse proxy in front of `http://127.0.0.1:8000`. For daily backups, add `CDP_BACKUP_DIR=/var/lib/cdp-champion-selection/backups` to the settings file. For an on-demand backup:

```bash
cd /opt/cdp-champion-selection && sudo -u cdp CDP_DB=/var/lib/cdp-champion-selection/cdp.sqlite3 \
  CDP_UPLOAD_DIR=/var/lib/cdp-champion-selection/uploads .venv/bin/python -m app.backup /var/lib/cdp-champion-selection/backups
```

On Windows Server without Docker the same steps apply with Python 3.12 for Windows, a service wrapper such as NSSM to run the `uvicorn` command, and IIS (with Application Request Routing) or another reverse proxy in front.

## Removing it

`docker compose down` stops it. `docker compose down -v` also **permanently deletes all data** in the `cdp-data` volume. Delete any copied backups too.
