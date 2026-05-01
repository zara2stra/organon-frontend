import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from uuid import uuid4

import requests
from flask import Flask, make_response, redirect, render_template, request
from flask_bootstrap import Bootstrap4
from werkzeug.utils import secure_filename

from api import api_route
from debug import debug_route
from job import job_route
from tools import Config, CouchDB

# --- Flask app setup --------------------------------------------------------

config = Config()

app = Flask(__name__)
app.register_blueprint(job_route)
app.register_blueprint(debug_route)
app.register_blueprint(api_route)
Bootstrap4(app)

logging.getLogger().handlers.clear()
logging.basicConfig(
    format="%(asctime)s %(levelname)s pid-%(process)d %(module)s:%(lineno)d %(message)s",
    datefmt="%m/%d/%Y %I:%M:%S %p",
    level=logging.DEBUG,
    stream=sys.stdout,
)

UPLOAD_LOCATION = "/mnt/temp-files/"
DOWNLOAD_LOCATION = "https://organon.emea.nutanix.com/files/"

uploaded_files = {}


# --- maintenance mode -------------------------------------------------------
# Toggle by creating/removing /app/MAINTENANCE inside the container,
# i.e. on the host: touch app_v2/MAINTENANCE  /  rm app_v2/MAINTENANCE
# Admins (see ADMIN_USERS below) can also toggle it from the in-app button.
MAINTENANCE_FLAG = os.path.join(os.path.dirname(__file__), "MAINTENANCE")

# Users allowed to toggle maintenance mode from the UI. Matched against the
# X-WEBAUTH-USER header set by Apache mod_auth_mellon (case-insensitive).
ADMIN_USERS = {"sergei.ivanov", "sergei.ivanov@nutanix.com"}


def _current_user():
    return (request.headers.get("X-WEBAUTH-USER") or "").strip()


def _is_admin():
    user = _current_user().lower()
    return bool(user) and user in {u.lower() for u in ADMIN_USERS}


@app.context_processor
def _inject_admin_flags():
    """Expose admin / maintenance state to every template."""
    return {
        "is_admin": _is_admin(),
        "maintenance_active": os.path.exists(MAINTENANCE_FLAG),
    }


@app.before_request
def _maintenance_gate():
    if not os.path.exists(MAINTENANCE_FLAG):
        return None
    # Let static assets pass through so the maintenance page can load its logo.
    if request.path.startswith("/static/"):
        return None
    # The admin toggle endpoints must remain reachable so admins can flip
    # the flag back off even while maintenance is on.
    if request.path.startswith("/admin/maintenance"):
        return None
    # Admins also bypass the gate entirely so they can keep using the site
    # to verify behaviour while the banner is on.
    if _is_admin():
        return None
    resp = make_response(render_template("maintenance.html"), 503)
    resp.headers["Retry-After"] = "300"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/admin/maintenance", methods=["GET"])
def maintenance_status():
    if not _is_admin():
        return make_response(("Forbidden", 403))
    return {"active": os.path.exists(MAINTENANCE_FLAG)}


@app.route("/admin/maintenance/toggle", methods=["POST"])
def maintenance_toggle():
    if not _is_admin():
        return make_response(("Forbidden", 403))
    user = _current_user() or "unknown"
    if os.path.exists(MAINTENANCE_FLAG):
        os.remove(MAINTENANCE_FLAG)
        active = False
    else:
        with open(MAINTENANCE_FLAG, "w") as f:
            f.write(f"enabled by {user}\n")
        active = True
    logging.info(f"Maintenance mode {'ENABLED' if active else 'DISABLED'} by {user}")
    return {"active": active}




# --- file upload (Dropzone chunked) -----------------------------------------

@app.route("/upload", methods=["GET", "POST"])
def upload():
    if request.method != "POST":
        return render_template("upload.html", uuid=uuid4())

    file = request.files["file"]
    save_path = os.path.join(UPLOAD_LOCATION, request.form["uuid"] + ".tgz")
    logging.info(f"save path: {save_path}")
    uploaded_files[request.form["uuid"]] = secure_filename(file.filename)

    current_chunk = int(request.form["dzchunkindex"])

    # Refuse to start a new upload that would overwrite an existing file. It is
    # OK to keep appending to an existing file (resumed upload).
    if os.path.exists(save_path) and current_chunk == 0:
        return make_response(("File already exists", 400))

    with open(save_path, "ab") as f:
        f.seek(int(request.form["dzchunkbyteoffset"]))
        f.write(file.stream.read())

    total_chunks = int(request.form["dztotalchunkcount"])
    if current_chunk + 1 == total_chunks:
        # Last chunk: validate the final size matches what Dropzone reported.
        actual_size = os.path.getsize(save_path)
        expected_size = int(request.form["dztotalfilesize"])
        if actual_size != expected_size:
            logging.error(
                f"File {file.filename} was completed but has a size mismatch. "
                f"Was {actual_size}, expected {expected_size}"
            )
            return make_response(("Size mismatch", 500))
        logging.info(f"File {file.filename} has been uploaded successfully")
    else:
        logging.debug(
            f"Chunk {current_chunk + 1} of {total_chunks} for file {file.filename} complete"
        )

    return make_response(("Chunk upload successful", 200))


@app.route("/upload_complete")
def upload_complete():
    uuid = request.args.get("uuid")
    file_name = request.args.get("filename")
    if not uuid:
        return render_template("error.html", error="You didn't tell which UUID you want to complete"), 400
    if not file_name:
        return render_template("error.html", error="You didn't provide the original file name"), 400
    if not os.path.exists(os.path.join(UPLOAD_LOCATION, uuid + ".tgz")):
        return render_template("error.html", error="Upload failed"), 400

    time_human = datetime.now(tz=timezone.utc).isoformat()
    time_unix = int(time.time())
    job_doc = f"job:{uuid}"
    creator = "file_uploader"

    job = {
        "_id": job_doc,
        "type": "job",
        "schema_version": 3,
        "current_status": "created",
        "worker_finished": False,
        "created_at": time_human,
        "created_at_unix": time_unix,
        "created_by": creator,
        "created_by_user": request.headers.get("X-WEBAUTH-USER", "web_upload"),
        "last_modified_at": time_human,
        "last_modified_at_unix": time_unix,
        "last_modified_by": creator,
        "source_http": DOWNLOAD_LOCATION + uuid + ".tgz",
        "source_original_name": file_name,
        "status_history": [{
            "previous_status": None,
            "new_status": "created",
            "change_time": time_human,
            "change_time_unix": time_unix,
            "change_by": creator,
        }],
        "assigned_worker": False,
        "attempts": 0,
    }

    if "organon_debug" in job["source_original_name"]:
        job["current_status"] = "debug"
        job["worker_finished"] = True

    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    body = json.dumps(job, separators=(",", ":"))
    response = requests.put(config.couchdb_url + job_doc, headers=headers, data=body)
    if response.status_code == 201:
        return redirect(f"/job?job={job_doc}", code=302)
    return make_response(
        (f"Failed to write to database: {response.status_code} {body}", 500)
    )


# --- job list ---------------------------------------------------------------

@app.route("/")
def job_list():
    couchdb = CouchDB()
    job_docs = couchdb.get_data(
        "_design/doc1/_view/jobs_frontend",
        params={"descending": "true"},
    )["rows"]

    jobs = []
    for job_data in job_docs:
        job = job_data["value"]
        job["_id"] = job_data["id"]
        job["created_at_short"] = job["created_at"].split(".")[0].replace("T", " ")

        start = job.get("series_start")
        end = job.get("series_end")
        if start and end:
            job["duration"] = round((end / 1000 - start / 1000) / 60)
        if start:
            job["series_start"] = datetime.fromtimestamp(start / 1000).strftime("%Y/%m/%d %H:%M:%S")
        if end:
            job["series_end"] = datetime.fromtimestamp(end / 1000).strftime("%Y/%m/%d %H:%M:%S")

        job["current_status"] = job["current_status"].replace("_", " ").capitalize()
        jobs.append(job)

    return render_template("list_jobs.html", jobs=jobs)


@app.route("/check_md5", methods=["POST"])
def check_md5():
    md5 = request.form.get("md5")
    if not md5:
        return "Missing md5", 400

    couchdb = CouchDB()
    jobs = couchdb.get_data(
        "_design/doc1/_view/jobs_by_md5",
        params={"key": f'"{md5}"'},
    )

    if not jobs:
        return "Empty", 500
    if not jobs["rows"]:
        return "No records", 400
    return jobs["rows"][0]["id"], 200


# --- error handlers ---------------------------------------------------------

@app.errorhandler(404)
def error_404(error):
    return render_template("error.html", error="This page doesn't exist"), 404


@app.errorhandler(500)
def error_500(error):
    uuid = uuid4()
    logging.critical(f"Logging error {uuid}")
    message = (
        f'Have a look at this <a href="/debug/logs?error={uuid}">log</a>, '
        'or visit Slack channel '
        '<a href="slack://channel?team=T0252CLM8&id=C01E4JY0P2P">#organon</a> '
        f'and mention error code:<br > {uuid}'
    )
    return render_template("error.html", error="There was a server error", extra=message), 500


if __name__ == "__main__":
    app.config["JSONIFY_PRETTYPRINT_REGULAR"] = True
    logging.info("Starting server...")
    app.run(host="0.0.0.0", debug=True)
