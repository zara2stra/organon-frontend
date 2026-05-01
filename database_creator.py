"""
database_creator.py - register a new InfluxDB database / Grafana datasource pair.

This script provisions a fresh measurement-bucket end-to-end:

  1. Create the database in InfluxDB 3 Core (if missing, respecting Core's
     5-database limit).
  2. Add a matching Grafana datasource pointing to InfluxDB 3 over its v1
     compatibility API (so existing InfluxQL-based dashboards keep working).
  3. Append the database name to the worker's ``influxdb_databases`` list in
     CouchDB so the worker is allowed to write to it.

Edit the constants below before running.  Authorization is disabled in this
deployment (--without-auth on the InfluxDB 3 server), so no token is required.
"""
import json
import urllib.parse
import urllib.request

# --- configuration -----------------------------------------------------------

new_database = "2009-admctl-queue-stats"

grafana_url = "http://organon-front-03.emea.nutanix.com/grafana/api/datasources"
grafana_api_key = "glsa_WA4su3pSCTqKBYJNGvLijHpwAh8xXq6K_c734dc25"

# InfluxDB 3 Core endpoint (in-cluster URL used by the Grafana datasource is
# resolved via Docker DNS - keep the public URL here only for admin tasks).
influx_admin_url = "http://localhost:8181"           # for create-database call from this host
influx_grafana_url = "http://apache:8281"         # what Grafana uses (Docker network)
influx_token = ""                                    # auth disabled

# CouchDB
couchdb_url = "http://admin:JF%24nuYH9VivJjHmeZRks@localhost:6984/organon"


# --- helpers -----------------------------------------------------------------

def _http(method, url, *, body=None, headers=None):
    headers = dict(headers or {})
    data = body.encode() if isinstance(body, str) else body
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        return urllib.request.urlopen(req).read()
    except urllib.error.HTTPError as e:
        return (e.code, e.read())


# --- 1. create database in InfluxDB 3 ---------------------------------------

print(f"Ensuring InfluxDB database '{new_database}' exists...")
body = json.dumps({"db": new_database})
headers = {"Content-Type": "application/json"}
if influx_token:
    headers["Authorization"] = f"Bearer {influx_token}"
res = _http("POST", f"{influx_admin_url}/api/v3/configure/database",
            body=body, headers=headers)
if isinstance(res, tuple):
    code, msg = res
    if code in (409,) or b"already exists" in (msg or b""):
        print("  already exists, OK")
    else:
        print(f"  WARN: HTTP {code}: {msg!r}")
else:
    print("  created")


# --- 2. add datasource in Grafana -------------------------------------------

print(f"Registering Grafana datasource '{new_database}'...")
ds_body = json.dumps({
    "type": "influxdb",
    "url": influx_grafana_url,
    "database": new_database,
    "access": "proxy",
    "jsonData": {
        "httpMode": "GET",
    },
    "name": new_database,
    "orgId": 1,
})
headers = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "Authorization": f"Bearer {grafana_api_key}",
}
res = _http("POST", grafana_url, body=ds_body, headers=headers)
if isinstance(res, tuple):
    code, msg = res
    if code == 409:
        print("  datasource already exists, OK")
    else:
        print(f"  ERR HTTP {code}: {msg!r}")
else:
    print("  added")


# --- 3. update worker:global in CouchDB -------------------------------------

print("Updating worker:global in CouchDB...")
doc = json.loads(_http("GET", f"{couchdb_url}/worker:global"))
dbs = doc.setdefault("influxdb_databases", [])
if new_database in dbs:
    print("  already registered, OK")
else:
    dbs.append(new_database)
    body = json.dumps(doc)
    res = _http("PUT", f"{couchdb_url}/worker:global",
                body=body, headers={"Content-Type": "application/json"})
    if isinstance(res, tuple):
        print(f"  ERR: {res!r}")
    else:
        print("  registered")
