#!/usr/bin/env python3
"""
Set fieldConfig.defaults.noValue = "0" on timeseries panels.

In Grafana's modern timeseries panel, when a series has a null at time T it
contributes nothing to a stacked area at that T - producing "triangles" when
sibling series have offset sampling. Setting noValue to 0 makes the renderer
substitute 0 for nulls, which is what the legacy "graph" panel did
implicitly and matches the prod look.
"""
import json
import os
import sys
import time
import urllib.request

GRAFANA = "http://localhost/grafana/api"
TOKEN = "glsa_WA4su3pSCTqKBYJNGvLijHpwAh8xXq6K_c734dc25"
BACKUP_DIR = "/home/nutanix/organon/grafana/migration_backups"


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


def patch_panel(p, counter):
    if p.get("type") == "row":
        for sp in p.get("panels", []) or []:
            patch_panel(sp, counter)
        return
    if p.get("type") != "timeseries":
        return

    fc = p.setdefault("fieldConfig", {})
    defaults = fc.setdefault("defaults", {})
    if defaults.get("noValue") != "0":
        defaults["noValue"] = "0"
        counter[0] += 1


def main():
    uids = sys.argv[1:] or ["gDHVdOyMz", "yLFy1OsMk", "KjxXrDsGk", "pIaPrvyMk"]
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")

    for uid in uids:
        src = http("GET", f"/dashboards/uid/{uid}")
        d = src["dashboard"]
        folder_uid = src["meta"].get("folderUid")

        with open(os.path.join(BACKUP_DIR, f"{uid}_{ts}_pre-novalue.json"), "w") as f:
            json.dump(src, f, indent=2)

        counter = [0]
        for p in d.get("panels", []):
            patch_panel(p, counter)

        if counter[0] == 0:
            print(f"  {uid} {d.get('title')!r}: nothing to patch")
            continue

        res = http("POST", "/dashboards/db", {
            "dashboard": d,
            "folderUid": folder_uid,
            "overwrite": True,
            "message": f"Set noValue=0 on {counter[0]} panel(s)",
        })
        print(f"  {uid} {d.get('title')!r}: {counter[0]} panel(s) -> v{res.get('version')}")


if __name__ == "__main__":
    main()
