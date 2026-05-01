#!/usr/bin/env python3
"""Restore a Grafana dashboard from a saved GET response backup."""
import json
import sys
import urllib.request

GRAFANA = "http://localhost/grafana/api"
TOKEN = "glsa_WA4su3pSCTqKBYJNGvLijHpwAh8xXq6K_c734dc25"


def http(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        GRAFANA + path, data=data, method=method,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
        },
    )
    return json.loads(urllib.request.urlopen(req).read())


def main():
    backup_path = sys.argv[1]
    with open(backup_path) as f:
        snap = json.load(f)
    d = snap["dashboard"]
    folder_uid = snap.get("meta", {}).get("folderUid")
    res = http("POST", "/dashboards/db", {
        "dashboard": d,
        "folderUid": folder_uid,
        "overwrite": True,
        "message": f"Revert to pre-today state from {backup_path}",
    })
    print(f"Restored {d.get('uid')} {d.get('title')!r} -> v{res.get('version')}")


if __name__ == "__main__":
    main()
