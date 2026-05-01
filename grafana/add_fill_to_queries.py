#!/usr/bin/env python3
"""
Add `fill(linear)` to InfluxQL targets that have a time GROUP BY but no fill().

Without this, time buckets in which a particular series didn't sample become
NULL.  In stacked area panels that draws as triangular gaps - the bug we hit
after migrating to the modern timeseries panel.
"""
import json
import os
import sys
import time
import urllib.request

GRAFANA = "http://localhost/grafana/api"
TOKEN = "glsa_WA4su3pSCTqKBYJNGvLijHpwAh8xXq6K_c734dc25"
BACKUP_DIR = "/home/nutanix/organon/grafana/migration_backups"

FILL_MODE = "linear"   # other choices: "previous", "0", "null", "none"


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


def patch_target(t):
    """Return True if the target was modified."""
    gb = t.get("groupBy")
    if not isinstance(gb, list):
        return False

    has_time = any(g.get("type") == "time" for g in gb)
    if not has_time:
        return False

    changed = False
    fill_entry = next((g for g in gb if g.get("type") == "fill"), None)
    if fill_entry is None:
        gb.append({"type": "fill", "params": [FILL_MODE]})
        changed = True
    elif fill_entry.get("params", [None])[0] != FILL_MODE:
        fill_entry["params"] = [FILL_MODE]
        changed = True

    # The "query" field is just a rendered preview Grafana shows in the editor.
    # Keep it in sync with the structured groupBy.
    q = t.get("query")
    if isinstance(q, str):
        import re
        new_q = re.sub(r"\s*fill\([^)]*\)\s*$", "", q.rstrip())
        new_q = new_q.rstrip() + f" fill({FILL_MODE})"
        if new_q != q:
            t["query"] = new_q
            changed = True

    return changed


def patch_panel(p, counter):
    if p.get("type") in ("row",):
        for sp in p.get("panels", []) or []:
            patch_panel(sp, counter)
        return
    for t in p.get("targets", []) or []:
        if patch_target(t):
            counter[0] += 1


def main():
    uids = sys.argv[1:] or ["gDHVdOyMz", "yLFy1OsMk", "KjxXrDsGk", "pIaPrvyMk"]
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")

    for uid in uids:
        src = http("GET", f"/dashboards/uid/{uid}")
        d = src["dashboard"]
        folder_uid = src["meta"].get("folderUid")

        # Backup before patching
        with open(os.path.join(BACKUP_DIR, f"{uid}_{ts}_pre-fill.json"), "w") as f:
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
            "message": f"Add fill({FILL_MODE}) to {counter[0]} time-grouped target(s)",
        })
        print(f"  {uid} {d.get('title')!r}: patched {counter[0]} target(s) -> v{res.get('version')}")


if __name__ == "__main__":
    main()
