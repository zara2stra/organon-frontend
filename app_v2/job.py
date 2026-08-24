import json
import logging
import operator
import time
import traceback
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlparse

import requests
from flask import Blueprint, redirect, render_template, request, url_for

from tools import Config, CouchDB

job_route = Blueprint(
    "job_route", __name__, template_folder="templates", static_folder="static"
)
couchdb = CouchDB()
config = Config()


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _format_ts_ms(value_ms):
    """Format a millisecond-epoch timestamp as the dashboard date format."""
    if not value_ms:
        return None
    return datetime.fromtimestamp(value_ms / 1000).strftime("%Y/%m/%d %H:%M:%S")


def get_job(job_id):
    """Look up a job document. Returns the doc, or a Flask response tuple on error."""
    if not job_id:
        return render_template("error.html", error="You didn't tell me what job to look for"), 400
    job = couchdb.get_data(job_id)
    if not job:
        return render_template("error.html", error="That job doesn't exist", extra=job_id), 400
    return job


def disabled_menus(job_id):
    """Return a {menu_name: 'disabled'|''} map driving the topbar.

    The map keeps Jinja templates simple - they just look up the value and
    interpolate it as a class name.
    """
    if not job_id:
        return 400

    job = couchdb.get_data(job_id)
    disabled = {
        "grafana": "disabled",
        "config": "disabled",
        "logs": "disabled",
        "initiator": "disabled",
        "objects": "disabled",
        "stargate_traces": "disabled",
        "dr_stats": "disabled",
    }

    if job["current_status"] == "archived":
        return disabled
    if job["assigned_worker"]:
        disabled["logs"] = ""

    if job["schema_version"] == 2 and isinstance(job.get("available_data"), list):
        logging.debug("Found V2 schema")
        if "2009_v1" in job["available_data"] and "2009_vdisk_stats_v1" in job["available_data"]:
            disabled["grafana"] = ""
        if "zeus_v2" in job["available_data"]:
            disabled["config"] = ""
        if job.get("initiator_table") and len(job["initiator_table"]) > 0:
            disabled["initiator"] = ""

    if job["schema_version"] == 3 and isinstance(job.get("parser_status"), dict):
        logging.debug("Found V3 schema")
        status = job["parser_status"]
        if "Parser2009" in status and status["Parser2009"]["success_counter"] > 0:
            disabled["grafana"] = ""
        if "ParserObjectsUpload" in status and status["ParserObjectsUpload"]["success_counter"] > 0:
            disabled["objects"] = ""

    if "2009-h-traces" in (job.get("objects_filetypes") or []):
        disabled["stargate_traces"] = ""

    fts = job.get("objects_filetypes") or []
    if "2020" in fts or "2020-entity-centric" in fts or any(str(t).startswith("2020-ec-") for t in fts):
        disabled["dr_stats"] = ""

    return disabled


# Hardcoded dashboard UID lookup. TODO: derive from Grafana search by tag.
_DASHBOARD_IDS = {
    "cluster": "gDHVdOyMz",
    "cvm": "yLFy1OsMk",
    "vm": "KjxXrDsGk",
    "vdisk": "pIaPrvyMk",
}


def get_dashboard_id(dashboard_name):
    return _DASHBOARD_IDS[dashboard_name]


def _format_disk_sizes(sizes_gb):
    """Format a list of disk sizes (GB) as a human-readable string."""
    parts = []
    for disk in sizes_gb:
        if disk > 1000:
            parts.append(f"{disk / 1000:.1f}TB")
        else:
            parts.append(f"{disk}GB")
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------


@job_route.route("/job")
def job():
    job_id = request.args.get("job")
    if not job_id:
        return render_template("error.html", error="You didn't tell me what job to look for"), 400

    job = couchdb.get_data(job_id)
    if not job:
        return render_template("error.html", error="That job doesn't exist", extra=job_id), 400

    job["created_at_short"] = job["created_at"].split(".")[0].replace("T", " ")
    job["prety_start"] = _format_ts_ms(job.get("series_start"))
    job["pretty_end"] = _format_ts_ms(job.get("series_end"))
    job["current_status"] = job["current_status"].replace("_", " ").capitalize()

    job["pretty_status_history"] = [
        {
            "change_time": datetime.fromtimestamp(s["change_time_unix"]).strftime("%Y/%m/%d %H:%M:%S"),
            "new_status": s["new_status"].replace("_", " ").capitalize(),
        }
        for s in job["status_history"]
    ]

    if job["current_status"] == "Copy from diamond" and job.get("copy_progress"):
        job["current_status"] = f"{job['current_status']} {job['copy_progress']}%"

    if job["schema_version"] >= 3:
        status = job.get("parser_status")
        zeus = zeus_json = False
        if status and "ParserZeus" in status and status["ParserZeus"]["success_counter"] > 0:
            try:
                zeus, zeus_json = build_config(job_id)
            except Exception as e:
                logging.critical(
                    f"Failed to parse Zeus data: {e} at line: {traceback.format_exc()}"
                )
        return render_template(
            "job_v3.html", job=job, disabled=disabled_menus(job_id),
            zeus=zeus, zeus_json=zeus_json,
        )

    return render_template("job.html", job=job, disabled=disabled_menus(job_id))


@job_route.route("/job/initiator")
def initiator():
    job_id = request.args.get("job")
    if not job_id:
        return "", 400

    job = couchdb.get_data(job_id)
    if not job:
        return render_template("error.html", error="That job doesn't exist", extra=job_id), 400
    if not job.get("initiator_table") or len(job["initiator_table"]) < 1:
        return render_template("error.html", error="That job doesn't have any initiator data", extra=job_id), 400

    initiators = [
        {
            "name": name,
            "url": "".join(f"&var-group={vdisk}" for vdisk in vdisks),
        }
        for name, vdisks in job["initiator_table"].items()
    ]

    return render_template(
        "job_initiator.html",
        initiators=initiators,
        job=job,
        disabled=disabled_menus(job_id),
    )


@job_route.route("/job/logs")
def logs():
    job_id = request.args.get("job")
    if not job_id:
        return render_template("error.html", error="You didn't tell me what job to look for"), 400

    job = couchdb.get_data(job_id)
    if not job:
        return render_template("error.html", error="That job doesn't exist", extra=job_id), 400
    if not job["assigned_worker"]:
        return render_template("error.html", error="No worker has been assigned to this job", extra=job_id), 400

    worker = couchdb.get_data(job["assigned_worker"])
    job_uuid = job["_id"].split(":")[1]
    url = f"{worker['log_url'].rstrip('/')}/{job_uuid}.log"

    try:
        response = requests.get(url, timeout=15)
    except requests.RequestException:
        return render_template("error.html", error="I can't connect to this worker", extra=worker["_id"]), 400
    if response.status_code != 200:
        return render_template("error.html", error="I can't find any logs for this job", extra=job_id), 400

    log_styles = {
        "INFO pid": "background-color: #bde9ba;",
        "WARNING pid": "background-color: #FFFF00;",
        "ERROR pid": "background-color: #FFA500;",
        "CRITICAL pid": "background-color: #FF0000; color: white;",
    }

    rows = []
    for line in response.text.split("\n"):
        # Mask any leaked CouchDB password.
        line = line.replace("uB83zTiLcSGf4J", "xxxxxx")
        style = next((s for marker, s in log_styles.items() if marker in line), "")
        rows.append(f'<tr><td style="{style}">{line}</td></tr>')

    return render_template(
        "job_logs.html",
        job=job,
        logs="\n".join(rows),
        disabled=disabled_menus(job_id),
    )


@job_route.route("/job/config")
def job_config():
    job_id = request.args.get("job")
    if not job_id:
        return render_template("error.html", error="You didn't tell me what job to look for"), 400

    zeus = couchdb.get_data(job_id + "/zeus.json")
    job = couchdb.get_data(job_id)
    if not job:
        return render_template("error.html", error="That job doesn't exist", extra=job_id), 400
    if not job.get("_attachments", {}).get("zeus.json"):
        return render_template("error.html", error="That job doesn't have any configuration data", extra=job_id), 400

    # Older zeus.json blobs stored single-element fields as a dict instead
    # of a list; coerce so the templates downstream can iterate uniformly.
    for key in ("rackable_unit_list", "node_list", "container_list", "disk_list"):
        if isinstance(zeus.get(key), dict):
            zeus[key] = [zeus[key]]

    clean = {"blocks": {}, "nodes": {}, "containers": []}

    # blocks
    for block in zeus["rackable_unit_list"]:
        clean["blocks"][block["rackable_unit_uuid"]] = {
            "model": block["rackable_unit_model_name"],
            "serial": block["rackable_unit_serial"],
        }

    # nodes
    for node in zeus["node_list"]:
        clean["nodes"][node["uuid"]] = {
            "id": node["service_vm_id"],
            "ip": node["service_vm_external_ip"],
            "position": node["node_position"],
            "host": node["hypervisor_key"],
            "memory": int(node["cvm_resource_state"]["memory_mb"] / 1000),
            "type": node["node_type"].lstrip("k"),
            "model": clean["blocks"][node["rackable_unit_uuid"]]["model"],
            "disks": {},
            "disk_strings": [],
        }

    # disks
    for disk in zeus["disk_list"]:
        node = clean["nodes"][disk["node_uuid"]]["disks"]
        size_gb = int(disk["disk_size"] / 1000 / 1000 / 1000)
        tier = disk["storage_tier"]
        node.setdefault(tier, []).append(size_gb)

    # disk display strings
    for node in clean["nodes"].values():
        for tier, disks in node["disks"].items():
            node["disk_strings"].append({
                "tier": tier,
                "count": len(disks),
                "sizes": _format_disk_sizes(disks),
            })
        node["disk_strings"].sort(key=operator.itemgetter("tier"))

    # containers
    for container in zeus["container_list"]:
        params = container["params"][0] if isinstance(container["params"], list) else container["params"]

        ec_value = params.get("erasure_code", "False")
        ec_display = f"True ({ec_value})" if ec_value != "False" else "False"

        compression = params.get("compression_type", "False").lstrip("k")
        delay = params.get("data_contraction_policy", {}).get("dedup_compress_delay_secs")
        if delay and isinstance(delay, int):
            compression = f"{compression} (delay: {round(delay / 60)} min)"

        clean["containers"].append({
            "name": container["container_name"],
            "id": container["container_id"],
            "rf": params.get("replication_factor", "Unknown"),
            "compression": compression,
            "dedupe_cache": params.get("fingerprint_on_write", "False"),
            "dedupe_content": params.get("data_contraction_policy", {}).get(
                "on_disk_dedup_policy", "False",
            ).lstrip("k").replace("Off", "False"),
            "erasure_coding": ec_display,
            "aes": params.get("aes_enabled", "False"),
        })
    clean["containers"].sort(key=operator.itemgetter("name"))

    # cluster summary
    aos_release = zeus.get("release_version", "")
    parts = aos_release.split("-")
    if len(parts) == 6 and len(parts[3].split(".")) > 1:
        aos_release = parts[3]

    clean["cluster"] = {
        "Basic information": {
            "Cluster Name": zeus.get("cluster_name", "Unknown"),
            "Cluster ID": zeus.get("cluster_id", "Unknown"),
            "Cluster UUID": zeus.get("cluster_uuid", "Unknown"),
        },
        "Configuration information": {
            "AOS release": aos_release,
            "Time zone": zeus.get("timezone", "Unknown"),
        },
        "Hardware count": {
            "No. of Racks": len(zeus.get("rack_list", [])),
            "No. of Blocks": len(zeus.get("rackable_unit_list", [])),
            "No. of Nodes": len(zeus.get("node_list", [])),
        },
    }
    clean["cluster_uuid"] = zeus.get("cluster_uuid", "Unknown")

    return render_template(
        "job_config.html",
        job=job,
        zeus=clean,
        zeus_json=json.dumps(zeus),
        disabled=disabled_menus(job_id),
    )


def build_config(job_id):
    """Build the v3-cluster summary used by job_v3.html.

    Differs from job_config() in that it tolerates dict-instead-of-list
    fields (some older zeus.json blobs) and stores per-disk metadata
    instead of counts.
    """
    zeus = couchdb.get_data(job_id + "/zeus.json")

    # Some older payloads stored single-element fields as dicts; coerce to lists.
    for key in ("rackable_unit_list", "node_list", "container_list"):
        if isinstance(zeus.get(key), dict):
            zeus[key] = [zeus[key]]

    clean = {"blocks": {}, "nodes": {}, "containers": []}

    for block in zeus.get("rackable_unit_list", []):
        clean["blocks"][block.get("rackable_unit_uuid")] = {
            "model": block.get("rackable_unit_model_name"),
            "serial": block.get("rackable_unit_serial"),
        }

    for node in zeus.get("node_list", []):
        clean["nodes"][node["uuid"]] = {
            "id": node.get("service_vm_id"),
            "ip": node.get("service_vm_external_ip"),
            "position": node.get("node_position"),
            "host": node.get("hypervisor_key"),
            "memory": int(node.get("cvm_resource_state").get("memory_mb") / 1000),
            "type": node.get("node_type").lstrip("k"),
            "model": clean["blocks"][node.get("rackable_unit_uuid")].get("model"),
            "tiers_totals": {},
            "disk_list": {},
        }

    for disk in zeus.get("disk_list", []):
        node = clean["nodes"].get(disk.get("node_uuid"), {})
        node_disks = node.get("disk_list", {})
        tier = disk.get("storage_tier")

        size_tb = float(disk.get("disk_size", 0) / 1000 / 1000 / 1000 / 1000)
        node["tiers_totals"][tier] = node["tiers_totals"].get(tier, 0) + size_tb

        node_disks.setdefault(tier, []).append({
            "disk_size_tb": size_tb,
            "disk_serial_id": disk.get("disk_serial_id", "Unknown"),
            "disk_mount_path": disk.get("mount_path", "Unknown"),
        })

    for container in zeus["container_list"]:
        params = container["params"][0] if isinstance(container["params"], list) else container["params"]

        ec_value = params.get("erasure_code", "False")
        ec_display = f"True ({ec_value})" if ec_value != "False" else "False"

        compression = params.get("compression_type", "False").lstrip("k")
        delay = params.get("data_contraction_policy", {}).get("dedup_compress_delay_secs")
        if delay and isinstance(delay, int):
            compression = f"{compression} (delay: {round(delay / 60)} min)"

        clean["containers"].append({
            "name": str(container["container_name"]),
            "id": container["container_id"],
            "rf": params.get("replication_factor", "Unknown"),
            "compression": compression,
            "dedupe_cache": params.get("fingerprint_on_write", "False"),
            "dedupe_content": params.get("data_contraction_policy", {}).get(
                "on_disk_dedup_policy", "False",
            ).lstrip("k").replace("Off", "False"),
            "erasure_coding": ec_display,
            "aes": params.get("aes_enabled", "False"),
        })
    clean["containers"].sort(key=operator.itemgetter("name"))

    aos_release = zeus.get("release_version", "")
    parts = aos_release.split("-")
    if len(parts) == 6 and len(parts[3].split(".")) > 1:
        aos_release = parts[3]

    clean["cluster"] = {
        "Basic information": {
            "Cluster Name": zeus.get("cluster_name", "Unknown"),
            "Cluster ID": zeus.get("cluster_id", "Unknown"),
            "Cluster UUID": zeus.get("cluster_uuid", "Unknown"),
        },
        "Configuration information": {
            "AOS release": aos_release,
            "Time zone": zeus.get("timezone", "Unknown"),
        },
        "Hardware count": {
            "No. of Racks": len(zeus.get("rack_list", [])),
            "No. of Blocks": len(zeus.get("rackable_unit_list", [])),
            "No. of Nodes": len(zeus.get("node_list", [])),
        },
    }
    clean["cluster_uuid"] = zeus.get("cluster_uuid", "Unknown")

    return clean, json.dumps(zeus)


@job_route.route("/job/rerun")
def rerun():
    job_id = request.args.get("job")
    force = request.args.get("force")
    if not job_id:
        return render_template("error.html", error="You didn't tell me what job to look for"), 400

    job = couchdb.get_data(job_id)
    if not job:
        return render_template("error.html", error="That job doesn't exist", extra=job_id), 400
    if force != "true":
        return render_template("job_rerun.html", job=job, disabled=disabled_menus(job_id))

    time_human = datetime.now(tz=timezone.utc).isoformat()
    time_unix = int(time.time())
    new_status = {
        "previous_status": job["current_status"],
        "new_status": "rerun",
        "change_time": time_human,
        "change_time_unix": time_unix,
        "change_by": "rerunner",
    }

    new_job = {
        "_id": job["_id"],
        "_rev": job["_rev"],
        "type": "job",
        "schema_version": 3,
        "current_status": "re-run",
        "worker_finished": False,
        "created_at": job["created_at"],
        "created_at_unix": job["created_at_unix"],
        "created_by": job["created_by"],
        "created_by_user": job.get("created_by_user", "Unknown"),
        "last_modified_at": time_human,
        "last_modified_at_unix": time_unix,
        "last_modified_by": "rerunner",
        "status_history": [new_status] + job["status_history"],
        "assigned_worker": job["assigned_worker"],
        "attempts": 0,
        "source_original_name": job.get("source_original_name", "Unknown"),
    }

    # Carry over source location / source pointers if they exist.
    for key in ("source_location", "source_diamond", "source_http"):
        if key in job:
            new_job[key] = job[key]

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    body = json.dumps(new_job, separators=(",", ":"))
    response = requests.put(config.couchdb_url + job_id, headers=headers, data=body)
    if response.status_code == 201:
        target = url_for("job_route.job", job=job_id)
        logging.debug(f"Redirect URL: {target}")
        return redirect(target, code=302)
    return f"Failed to write to database: {response.status_code} {body}"


@job_route.route("/job/alldashboards")
def alldashboards():
    job_id = request.args.get("job")
    if not job_id:
        return "", 400

    job = couchdb.get_data(job_id)
    if not job:
        return render_template("error.html", error="That job doesn't exist", extra=job_id), 400

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {config.grafana_api_key}",
    }
    response = requests.get(
        f"{config.grafana_url}/search",
        headers=headers,
        params={"query": "%", "type": "dash-db"},
        timeout=15,
    )
    dashboards = response.json() if response.status_code == 200 else []

    dash_struct = {}
    for dash in dashboards:
        if "builtin" in dash["tags"]:
            continue
        dash_struct.setdefault(dash["folderTitle"], []).append({
            "name": dash["title"],
            "url": dash["url"],
        })

    return render_template(
        "alldashboards.html",
        job=job,
        disabled=disabled_menus(job_id),
        dashboards=dash_struct,
    )


@job_route.route("/job/dashboard")
def dashboard():
    if request.args.get("tab_url"):
        # Request comes from inside an embedded Grafana dashboard - keep its query.
        url = urlparse(request.args.get("tab_url"))
        url_params = dict(parse_qsl(url.query))
        dashboard_name = url.path.split("/")[-1]
        job_id = url_params["var-job"]
        dashboard_id = get_dashboard_id(dashboard_name)
        job = get_job(job_id)
        tab_url = f"/grafana/d/{dashboard_id}/{dashboard_name}?orgId=1&{url.query}&kiosk"
    else:
        # Default tab content from the Organon home page.
        dashboard_name = request.args.get("name")
        job_id = request.args.get("job")
        dashboard_id = get_dashboard_id(dashboard_name)
        job = get_job(job_id)
        tab_url = (
            f"/grafana/d/{dashboard_id}/{dashboard_name}?orgId=1"
            f"&from={job['series_start']}&to={job['series_end']}"
            f"&var-job={job['_id']}&kiosk"
        )

    return render_template(
        "job_dashboard.html",
        dashboard_name=dashboard_name,
        dashboard_id=dashboard_id,
        job=job,
        tab_url=tab_url,
    )


@job_route.route("/job/filebrowser")
def filebrowser():
    job_id = request.args.get("job")
    job = couchdb.get_data(job_id)
    zeus = couchdb.get_data(job_id + "/zeus.json")

    cvms = sorted(node["service_vm_external_ip"] for node in zeus["node_list"])

    if not job.get("_attachments", {}).get("objects.json"):
        return render_template("error.html", error="That job doesn't have any objects data", extra=job_id), 400

    file_types = sorted(job.get("objects_filetypes", []))

    return render_template(
        "job_filebrowser.html",
        job=job,
        cvms=cvms,
        disabled=disabled_menus(job_id),
        file_types=file_types,
    )



@job_route.route("/job/stargate_traces")
def stargate_traces():
    job_id = request.args.get("job")
    job = couchdb.get_data(job_id)
    if not job:
        return render_template("error.html", error="That job doesn't exist", extra=job_id), 400

    cvms = []
    zeus = couchdb.get_data(job_id + "/zeus.json")
    if zeus and isinstance(zeus, dict) and zeus.get("node_list"):
        cvms = sorted(node["service_vm_external_ip"] for node in zeus["node_list"])

    has_traces = "2009-h-traces" in (job.get("objects_filetypes") or [])
    return render_template(
        "job_stargate_traces.html",
        job=job,
        cvms=cvms,
        has_traces=has_traces,
        disabled=disabled_menus(job_id),
    )



@job_route.route("/job/dr_stats")
def dr_stats():
    job_id = request.args.get("job")
    job = couchdb.get_data(job_id)
    if not job:
        return render_template("error.html", error="That job doesn't exist", extra=job_id), 400

    fts = job.get("objects_filetypes") or []
    has_dr = "2020" in fts or "2020-entity-centric" in fts or any(str(t).startswith("2020-ec-") for t in fts)
    return render_template(
        "job_dr_stats.html",
        job=job,
        has_dr=has_dr,
        disabled=disabled_menus(job_id),
    )
