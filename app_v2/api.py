import gzip
import json
import logging

import boto3
import urllib3
from flask import Blueprint, jsonify, make_response, request

from api_file_parsers import parser
from tools import Config, CouchDB
from stargate_traces import parse_file_cached, waterfall_for
from dr_stats import build_overview, collect_meta, fetch_html, parse_ec_entity

# Suppress chatty third-party debug logs.
for noisy in ("boto3", "botocore", "s3transfer"):
    logging.getLogger(noisy).setLevel(logging.CRITICAL)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


api_route = Blueprint(
    "api_route", __name__, template_folder="templates", static_folder="static"
)
couchdb = CouchDB()
config = Config()


@api_route.route("/api/file_list", methods=["POST"])
def file_list():
    job_id = request.form.get("job")
    file_type = request.form.get("file_type")
    cvm = request.form.get("cvm")

    files = couchdb.get_data(job_id + "/objects.json") or []

    result = {}
    for file in files:
        if file["file_type"] == file_type and file.get("cvm_ip") == cvm:
            result[file["file_time"]] = file["filename"]

    return jsonify(result)


@api_route.route("/api/file_fetch", methods=["POST"])
def file_fetch():
    file_key = request.form.get("file")
    if not file_key or file_key == "undefined":
        return ""

    client = boto3.client("s3", **config.objects_s3)
    obj = client.get_object(Bucket=config.objects_bucket, Key=file_key)
    data = obj.get("Body").read()

    is_html = ".html" in file_key
    is_gzipped = ".gz" in file_key

    # Decompress unless this is a gzipped HTML blob (those are passed through).
    if is_gzipped and not is_html:
        data = gzip.decompress(data).decode("utf-8")
    elif not is_gzipped and isinstance(data, bytes):
        data = data.decode("utf-8")

    # Run any per-file-type fixups.
    if isinstance(data, str):
        data = parser(file_key, data)

    # Pretty-print JSON files.
    if ".json" in file_key and isinstance(data, str):
        data = json.dumps(json.loads(data), indent=4)

    # Wrap plain text in <pre> so the browser keeps the formatting.
    if not is_html and isinstance(data, str):
        data = "<pre>\n" + data + "</pre>"

    # Re-compress everything that isn't already a gzipped HTML blob.
    if (is_gzipped and not is_html) or not is_gzipped:
        if isinstance(data, str):
            data = gzip.compress(data.encode("utf-8"))

    response = make_response(data, 200)
    response.headers["Content-Encoding"] = "gzip"
    return response


@api_route.route("/api/stargate_traces/meta", methods=["POST"])
def stargate_traces_meta():
    job_id = request.form.get("job")
    files = couchdb.get_data(job_id + "/objects.json") or []
    samples = {}
    for item in files:
        if item.get("file_type") != "2009-h-traces":
            continue
        samples.setdefault(item.get("cvm_ip"), []).append({
            "time": item["file_time"],
            "filename": item["filename"],
        })
    for items in samples.values():
        items.sort(key=lambda x: x["time"])
    return jsonify({"cvms": sorted(samples), "samples": samples})


@api_route.route("/api/stargate_traces/parse", methods=["POST"])
def stargate_traces_parse():
    file_key = request.form.get("file")
    if not file_key or file_key == "undefined":
        return jsonify({"error": "missing file"}), 400
    client = boto3.client("s3", **config.objects_s3)
    entry = parse_file_cached(client, config.objects_bucket, file_key)
    payload = dict(entry["summary"])
    payload["file"] = file_key
    return jsonify(payload)


@api_route.route("/api/stargate_traces/activity", methods=["POST"])
def stargate_traces_activity():
    file_key = request.form.get("file")
    try:
        activity_id = int(request.form.get("id"))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid activity id"}), 400
    if not file_key:
        return jsonify({"error": "missing file"}), 400
    client = boto3.client("s3", **config.objects_s3)
    entry = parse_file_cached(client, config.objects_bucket, file_key)
    events = waterfall_for(entry, activity_id)
    if events is None:
        return jsonify({"error": "activity not found"}), 404
    return jsonify({"id": activity_id, "events": events})



@api_route.route("/api/dr_stats/meta", methods=["POST"])
def dr_stats_meta():
    job_id = request.form.get("job")
    files = couchdb.get_data(job_id + "/objects.json") or []
    return jsonify(collect_meta(files))


@api_route.route("/api/dr_stats/overview", methods=["POST"])
def dr_stats_overview():
    job_id = request.form.get("job")
    job = couchdb.get_data(job_id) or {}
    files = couchdb.get_data(job_id + "/objects.json") or []
    client = boto3.client("s3", **config.objects_s3)
    payload = build_overview(client, config.objects_bucket, files, job.get("cluster_name") or "")
    return jsonify(payload)


@api_route.route("/api/dr_stats/vm", methods=["POST"])
def dr_stats_vm():
    file_key = request.form.get("file")
    if not file_key or file_key == "undefined":
        return jsonify({"error": "missing file"}), 400
    client = boto3.client("s3", **config.objects_s3)
    html = fetch_html(client, config.objects_bucket, file_key)
    payload = parse_ec_entity(html)
    payload["file"] = file_key
    return jsonify(payload)
