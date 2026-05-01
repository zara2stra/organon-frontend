import gzip
import json
import logging

import boto3
import urllib3
from flask import Blueprint, jsonify, make_response, request

from api_file_parsers import parser
from tools import Config, CouchDB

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
