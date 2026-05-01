from tools import CouchDB, Config
from datetime import datetime, timezone
from flask import Blueprint, render_template, request, redirect, jsonify, make_response
import json
import logging
import boto3
import urllib3
import gzip
from api_file_parsers import parser

# Supress debug logs from other packages
logging.getLogger('boto3').setLevel(logging.CRITICAL)
logging.getLogger('botocore').setLevel(logging.CRITICAL)
logging.getLogger('s3transfer').setLevel(logging.CRITICAL)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

api_route = Blueprint('api_route', __name__, template_folder="templates", static_folder="static")
couchdb = CouchDB()
config = Config()

@api_route.route ("/api/file_list", methods=['POST'])
def file_list():
    job_id = request.form.get('job')
    file_type = request.form.get('file_type')
    cvm = request.form.get('cvm')
    file_list = couchdb.get_data(job_id + "/objects.json")

    final_list = {}
    for file in file_list:
        if file['file_type'] == file_type and file.get('cvm_ip') == cvm:
            time = file['file_time']
            name = file['filename']
            final_list[time] = name

    return jsonify(final_list)

@api_route.route ("/api/file_fetch", methods=['POST'])
def file_fetcj():
    file = request.form.get('file')
    if file == "undefined":
        return ""

    objects = {
    "endpoint_url": "https://organon-prod.organon-objects.emea.nutanix.com",
    "aws_access_key_id": "KtVNPE9LYE42L8b5UX5xRwcYlNMB7QOW",
    "aws_secret_access_key": "dSa62mxeDO3D3xlvPPqMfDfuyiby2wgs",
    "verify": False
  }

    client = boto3.client('s3', **objects)

    obj = client.get_object(Bucket="organon-prod", Key=file)
    data = obj.get('Body').read()

    # First decompress data if gzip but not HTML
    if not ".html" in file and ".gz" in file:
        data = gzip.decompress(data).decode("utf-8")
    elif not ".gz" in file and isinstance(data, bytes): 
        data = data.decode("utf-8")

    # Apply any special parsers to modify the file, skip compressed HTML files
    if isinstance(data, str):
        data = parser(file, data)

    # Convert JSON
    if ".json" in file and isinstance(data, str):
        data = json.dumps(json.loads(data), indent=4)

    # Add <pre> tags to non-html data
    if not ".html" in file and isinstance(data, str):
        data = "<pre>\n"+data+"<pre>"

    # (Re)compress data
    if (not ".html" in file and ".gz" in file) or not ".gz" in file:
        data = gzip.compress(bytes(data, 'utf-8'))

    response = make_response(data, 200)
    response.headers["Content-Encoding"] = "gzip"
    return response
