# Organon Frontend

Production frontend stack for the Organon performance analyzer at
[https://organon.emea.nutanix.com](https://organon.emea.nutanix.com).

This repository is a snapshot of `/home/nutanix/organon/` from the live
production host (`organon-front-01.emea.nutanix.com`) plus a `ssl/` directory
holding the TLS / SAML material that the stack mounts at runtime, plus a
`couchdb-seeds/` directory holding the configuration documents the apps need
in CouchDB.

The repo is **deliberately self-contained**: cloning it onto a fresh host and
following the bootstrap section below recreates the full HTTPS / OKTA / Grafana
/ InfluxDB 3 / CouchDB / Flask stack.

> Private repo. Production credentials (CouchDB admin password, S3 access keys,
> SAML signing keys) are committed on purpose so that the rebuild path stays
> trivial. **Do not** fork or make this repo public.

---

## Architecture

```
                        Internet
                           │
                       (443 / 80 / 6984)
                           │
                ┌──────────▼──────────┐
                │  apache (organon-   │   TLS termination, HTTP→HTTPS,
                │  apache, Ubuntu     │   OKTA SAML SSO via mod_auth_mellon,
                │  24.04 + httpd)     │   reverse proxy, header surgery
                └──┬───────┬───────┬──┘
                   │       │       │
        /grafana/  │  /    │  /couchdb/
                   │       │       │
          ┌────────▼┐  ┌───▼────┐ ┌▼────────┐
          │ grafana │  │ flask  │ │ couchdb │
          │ 10.4.15 │  │ apps   │ │ 3.5     │
          └───┬─────┘  └───┬────┘ └────┬────┘
              │            │           │
              └────────────┼───────────┘
                           ▼
                    ┌───────────────┐
                    │ influxdb 3    │   Receives writes from workers
                    │ Core (3.9.1)  │   (v1 line-protocol compat),
                    │  port 8181    │   read by Grafana (InfluxQL).
                    └───────────────┘
```

Workers run on separate hosts (`organon-worker-04.emea.nutanix.com`, …) and
talk only to CouchDB (jobs queue) and InfluxDB (metric writes). They are kept
in a sibling repo (`organon-worker`).

---

## Repo layout

```
.
├── docker-compose.yaml         orchestrates the six containers below
├── apache/                     reverse-proxy + SAML config (built into image)
│   ├── Dockerfile              Apache 2.4 on Ubuntu 24.04 + mod_auth_mellon
│   ├── organon.conf            vhosts (:443 HTTPS, :80 redirect, :6984 CouchDB, :8281 InfluxDB)
│   └── mellon.conf             SAML / OKTA settings
├── app_v2/                     primary Flask app (Python 3.12, Flask 3.1)
│   ├── Dockerfile
│   ├── main.py / api.py / job.py / debug.py / tools.py
│   ├── api_file_parsers.py
│   ├── static/  (CSS, theme.js, logo, etc.)
│   └── templates/
├── app_v1/                     legacy Flask app, kept for old job views
├── cli/                        small CLI client for batch operations
├── grafana/                    grafana.ini + provisioned dashboards + the
│                               JS hook that rewrites CVM IDs → IPs
├── influxdb/                   influxdb.conf (legacy v1 reference; v3 is
│                               configured via env vars in docker-compose)
├── ssl/                        TLS + SAML key material (mounted by compose)
│   ├── organon.pem / .key      public TLS cert + key for organon.emea.nutanix.com
│   ├── mellon.crt / .key       SP signing cert / key for SAML
│   ├── mellon.xml              SP metadata (uploaded to OKTA)
│   ├── couchdb.pem / .key /…   CouchDB internal TLS material
│   └── couchdb_ca.pem
├── couchdb/
│   └── local.ini               CouchDB seed config (port 6984, session
│                               secret) — bind-mounted as /opt/couchdb/etc/
│                               local.d/organon.ini
├── couchdb-seeds/              CouchDB docs needed for a fresh DB
│   ├── _design__doc1.json      views: jobs_pending, jobs_frontend, jobs_by_md5
│   ├── worker:global.json      common config for every worker (S3 keys,
│   │                           influx url, parser timeouts, …)
│   ├── worker:1.json … worker:5.json
│   ├── parser:*.json           one config doc per parser (regexes, sections)
│   └── influxdb:global.json    historical InfluxDB metadata doc
├── database_creator.py         one-shot script that creates the CouchDB DB,
│                               seeds it, and registers Grafana datasources
├── fix_dashboards.py           idempotent helper that re-pins dashboard
│                               folder UIDs / datasource UIDs after restore
├── README.md                   this file
└── .gitignore
```

---

## Prerequisites

### Host

* Rocky Linux 9 (or any RHEL-9 family). Tested on Rocky 9.7 with kernel 5.14.
* Docker Engine **≥ 23** and the Docker Compose v2 plugin
  (`docker compose`, not the legacy `docker-compose`).
* Ports `80`, `443`, `6984`, `8281` reachable from the network.
* `/mnt/datastore1` (≥ 4 TB) and `/mnt/temp-files` mounted on the host. The
  former holds extracted job data shared with workers; the latter holds the
  uploaded `.tgz` bundles.

### DNS / certificates

* `organon.emea.nutanix.com` resolves to this host's public IP.
* The PEM in `ssl/organon.pem` and key in `ssl/organon.key` are valid for that
  hostname. Renew via the usual Nutanix internal CA process.
* The CouchDB internal TLS material in `ssl/couchdb*.pem` is **only** used
  inside the docker network; rotation is independent of the public cert.

### OKTA SAML

* The OKTA app `exk1jytbwscKokagz0h8` (Nutanix tenant) is registered with the
  SP metadata in `ssl/mellon.xml`.
* The IdP metadata is fetched at Docker **build** time by `apache/Dockerfile`
  (`ADD https://nutanix.okta.com/.../sso/saml/metadata`). If you point at a
  different IdP, edit the `ADD` line and rebuild the apache image.
* The user's `email` claim populates `X-WEBAUTH-USER` for both Flask and
  Grafana.

---

## Bootstrap from a clean host

```bash
# 1. clone
sudo mkdir -p /home/nutanix
sudo chown nutanix:nutanix /home/nutanix
cd /home/nutanix
git clone <this-repo-url> organon
cd organon

# 2. place the SSL material where docker-compose expects it
mkdir -p /home/nutanix/ssl
cp -r ssl/. /home/nutanix/ssl/

# 3. data mounts (these are bind-mounted by docker-compose.yaml)
sudo mkdir -p /mnt/datastore1 /mnt/temp-files /mnt/couchdb /mnt/grafana /mnt/influxdb3
sudo chown -R nutanix:nutanix /mnt/datastore1 /mnt/temp-files
sudo chown -R 5984:5984       /mnt/couchdb         # CouchDB official UID
sudo chown -R 472:472         /mnt/grafana         # grafana user
sudo chown -R 1500:1500       /mnt/influxdb3       # matches "user:" in compose

# 4. seed CouchDB's local.ini so it boots with port 6984 and the right secret
sudo cp couchdb/local.ini /mnt/couchdb/local.ini
sudo chown 5984:5984 /mnt/couchdb/local.ini

# 5. build images and start the stack
sudo docker compose build
sudo docker compose up -d

# 6. wait ~30s for CouchDB to finish first-boot, then seed it
#    (creates /organon DB, system users, datasources)
python3 database_creator.py

# 7. seed the configuration documents (parsers, workers, design views)
COUCH='https://admin:JF%24nuYH9VivJjHmeZRks@organon.emea.nutanix.com:6984/organon'
for f in couchdb-seeds/*.json; do
  id=$(basename "$f" .json | sed 's|^_design__|_design/|')
  enc=$(python3 -c "import urllib.parse,sys;print(urllib.parse.quote(sys.argv[1]))" "$id")
  curl -sk -X PUT "$COUCH/$enc" \
       -H 'Content-Type: application/json' \
       --data-binary @"$f" >/dev/null
done
```

After step 6 you should be able to:

* `https://organon.emea.nutanix.com/`           → OKTA login → Flask UI
* `https://organon.emea.nutanix.com/grafana/`   → Grafana, same SSO
* `https://organon.emea.nutanix.com:6984/_utils/` → Fauxton (admin / password
  from `database_creator.py`)

---

## CouchDB credentials

* Admin user / password live in `docker-compose.yaml` (env vars on the couchdb
  service) and in the connection strings hard-coded in `app_v2/tools.py` and
  `database_creator.py`.
* A second admin user (`organon` / different password) exists so the legacy
  `carbon organon-upload` tool from the diamond server keeps working — that
  tool has its credentials hard-coded.
* If you rotate either password, update both:
  - the env var in `docker-compose.yaml`
  - the `couchdb_url` inside `app_v2/tools.py`, `app_v1/tools.py`,
    `database_creator.py`, **and** every worker's `config.local.json`.

---

## Day-2 operations

### Restart a single service

```bash
sudo docker compose restart organon-app-v2     # picks up Python edits
sudo docker compose restart apache             # picks up vhost / mellon edits
sudo docker compose restart grafana
```

### Toggle the maintenance banner

`sergei.ivanov` sees a button next to the user chip in the navbar. Anyone else
is hidden from it. Programmatic equivalent:

```bash
# enable
ssh nutanix@organon.emea.nutanix.com 'touch /home/nutanix/organon/app_v2/MAINTENANCE'

# disable
ssh nutanix@organon.emea.nutanix.com 'rm /home/nutanix/organon/app_v2/MAINTENANCE'
```

The flag file is bind-mounted at `/app/MAINTENANCE` inside `organon-app-v2`,
so a Flask `before_request` handler picks it up immediately — no restart
needed. Admins (the `ADMIN_USERS` set in `app_v2/main.py`) bypass the gate.

### Updating Grafana dashboards

Dashboards are sourced from `grafana/dashboards/*.json` and provisioned at
container start. Edits made in the Grafana UI live in the Grafana DB and are
**lost** on rebuild — to persist them export with
`fix_dashboards.py --export <uid>` and commit the resulting JSON.

### Renewing the public TLS cert

```bash
# replace the two files in ssl/
cp new-fullchain.pem ssl/organon.pem
cp new-private.key   ssl/organon.key

# also copy onto the host so the bind mount sees them
cp new-fullchain.pem /home/nutanix/ssl/organon.pem
cp new-private.key   /home/nutanix/ssl/organon.key

sudo docker compose restart apache
```

---

## Known gotchas

* **InfluxDB 3 has no row-level DELETE.** A worker's `clean_job(...)` call
  emits a WARNING and continues; reruns rely on idempotent
  `(measurement, tags, time)` upserts.
* **InfluxDB 3 enforces 500 columns / table.** This is the reason
  `parser_hvars.py` (in the worker repo) skips the wide
  `pithos / spinlock / threadpool / ...` measurements.
* **Grafana POSTs include a multi-value `Accept` header** that InfluxDB 3
  refuses ("invalid mime type"). The apache vhost on `:8281` strips
  `Accept` from any forwarded POST — do not remove that line.
* **CVM IDs in dropdowns:** InfluxDB 3 doesn't implement
  `SHOW TAG VALUES`, so a runtime JS hook in `grafana/index.html` rewrites
  the variable-query response before Grafana parses it.
* **Cluster IOPS panels** are kept on the deprecated `graph` panel type on
  purpose — the modern `timeseries` renderer breaks stacked area output for
  this dataset. `grafana/migration_backups/` holds the rollback copies.

---

## Promoting / failing over

The current production cutover used a DNS swap. To swap back to the previous
hardware:

1. Stop the stack here: `sudo docker compose down`.
2. Bring up the same stack on the other host (clone of this repo, same
   `/home/nutanix/ssl/` material).
3. Update DNS so `organon.emea.nutanix.com` points at the new host.

Workers don't need to be restarted — they reach CouchDB by hostname, not IP.
