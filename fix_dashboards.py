import requests, json, re

token = "glsa_WA4su3pSCTqKBYJNGvLijHpwAh8xXq6K_c734dc25"
headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}

r = requests.get("http://grafana:3000/api/datasources", headers=headers)
ds_uid_map = {}
for ds in r.json():
    ds_uid_map[ds["name"]] = ds["uid"]

ds_var_map = {
    "${DS_2009}": {"type": "influxdb", "uid": ds_uid_map.get("2009", "")},
    "${DS_CVM}": {"type": "influxdb", "uid": ds_uid_map.get("cvm", "")},
    "${DS_2009-VDISK-STATS}": {"type": "influxdb", "uid": ds_uid_map.get("2009-vdisk-stats", "")},
    "${DS_2009-LATENCY}": {"type": "influxdb", "uid": ds_uid_map.get("2009-latency", "")},
    "${DS_2009-CACHE-STATS}": {"type": "influxdb", "uid": ds_uid_map.get("2009-cache-stats", "")},
    "${DS_2009-ADMCTL-QUEUE-STATS}": {"type": "influxdb", "uid": ds_uid_map.get("2009-admctl-queue-stats", "")},
    "${DS_2009-OPLOG-FLUSH-STATS}": {"type": "influxdb", "uid": ds_uid_map.get("2009-oplog-flush-stats", "")},
    "${DS_H-VARS}": {"type": "influxdb", "uid": ds_uid_map.get("H-vars", "")},
    "${DS_METADATA}": {"type": "influxdb", "uid": ds_uid_map.get("metadata", "")},
}

broken_dashboards = [
    "DyNjCm2Mz", "1Bd-s4hMk", "8n5ZbzIGz",
    "CnMUQLtMz", "iT7tgjpMz", "ddIKZEtMk"
]

for uid in broken_dashboards:
    r = requests.get("http://grafana:3000/api/dashboards/uid/" + uid, headers=headers)
    resp = r.json()
    dash = resp["dashboard"]
    folder_id = resp["meta"].get("folderId", 0)

    dash_str = json.dumps(dash)

    patterns = set(re.findall(r'\$\{DS_[^}]+\}', dash_str))
    print(f"  {dash.get('title', uid)}: found DS_ patterns: {patterns}")

    for pattern in patterns:
        if pattern in ds_var_map and ds_var_map[pattern]["uid"]:
            replacement = json.dumps(ds_var_map[pattern])
            dash_str = dash_str.replace('"' + pattern + '"', replacement)
            dash_str = dash_str.replace(pattern, ds_var_map[pattern]["uid"])
        else:
            print(f"  WARNING: no mapping for {pattern}")

    dash = json.loads(dash_str)
    dash.pop("id", None)

    payload = {
        "dashboard": dash,
        "folderId": folder_id,
        "overwrite": True
    }

    r2 = requests.post("http://grafana:3000/api/dashboards/db", headers=headers, json=payload)
    print(f"  {dash.get('title', uid)}: {r2.status_code} {r2.text[:200]}")
