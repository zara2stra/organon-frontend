from tools import CouchDB, Config, create_latest_log
from job import job_route
from debug import debug_route
from api import api_route

from flask_bootstrap import Bootstrap4
from flask import Flask, render_template, request, make_response, redirect
from werkzeug.utils import secure_filename
import requests
import logging
import sys
import json
from datetime import datetime, timezone
import time
import os
from uuid import uuid4
from urllib import parse

config = Config()
# create_latest_log()

app = Flask(__name__)
app.register_blueprint(job_route)
app.register_blueprint(debug_route)
app.register_blueprint(api_route)
bootstrap = Bootstrap4(app)

logging.getLogger().handlers.clear()

logging.basicConfig(
    format='%(asctime)s %(levelname)s pid-%(process)d %(module)s:%(lineno)d %(message)s',
    datefmt='%m/%d/%Y %I:%M:%S %p', level=logging.DEBUG,
    stream=sys.stdout
)

uploaded_files = {}
upload_location = "/mnt/temp-files/"
download_location = "http://organon-front-03.emea.nutanix.com/files/"

@app.route ("/upload", methods=['GET', 'POST'])
def upload():
    if request.method == 'POST':
        file = request.files['file']
        save_path = os.path.join(upload_location, request.form['uuid'] + ".tgz")
        logging.info(f"save path: {save_path}")
        uploaded_files[request.form['uuid']] = secure_filename(file.filename)
        
        current_chunk = int(request.form['dzchunkindex'])
        
        # If the file already exists it's ok if we are appending to it,
        # but not if it's new file that would overwrite the existing one
        if os.path.exists(save_path) and current_chunk == 0:
            # 400 and 500s will tell dropzone that an error occurred and show an error
            return make_response(('File already exists', 400))
            
        with open(save_path, 'ab') as f:
            f.seek(int(request.form['dzchunkbyteoffset']))
            f.write(file.stream.read())

        total_chunks = int(request.form['dztotalchunkcount'])

        if current_chunk + 1 == total_chunks:
            # This was the last chunk, the file should be complete and the size we expect
            if os.path.getsize(save_path) != int(request.form['dztotalfilesize']):
                logging.error(f"File {file.filename} was completed, "
                        f"but has a size mismatch."
                        f"Was {os.path.getsize(save_path)} but we"
                        f" expected {request.form['dztotalfilesize']} ")
                return make_response(('Size mismatch', 500))
            else:
                logging.info(f'File {file.filename} has been uploaded successfully')
        else:
            logging.debug(f'Chunk {current_chunk + 1} of {total_chunks} '
                    f'for file {file.filename} complete')

        return make_response(("Chunk upload successful", 200))

    else:
        return render_template('upload.html', uuid = uuid4())


@app.route ("/upload_complete")
def upload_complete():
    uuid = request.args.get('uuid')
    file_name = request.args.get('filename')
    if not uuid:
        return render_template('error.html', error="You didn't tell which UUID you want to complete"), 400
    elif not file_name:
        return render_template('error.html', error="You didn't provide the original file name"), 400
    elif not os.path.exists(os.path.join(upload_location, uuid + ".tgz")):
        return render_template('error.html', error="Upload failed"), 400

    time_human = datetime.now(tz=timezone.utc).isoformat()
    time_unix = int(time.time())
    job_doc = f"job:{uuid}"
    my_name = "file_uploader"

    job = {
        "_id": job_doc,
        "type": "job",
        "schema_version": 3,
        "current_status": "created",
        "worker_finished": False,
        "created_at": time_human,
        "created_at_unix": time_unix,
        "created_by": my_name,
        "created_by_user": request.headers.get('X-WEBAUTH-USER', "web_upload"),
        "last_modified_at": time_human,
        "last_modified_at_unix": time_unix,
        "last_modified_by": my_name,
        "source_http": download_location + uuid + ".tgz",
        "source_original_name": file_name,
        "status_history": [
            {
            "previous_status": None,
            "new_status": "created",
            "change_time": time_human,
            "change_time_unix": time_unix,
            "change_by": my_name
            }
        ],
        "assigned_worker": False,
        "attempts": 0
    }

    if "organon_debug" in job["source_original_name"]:
        job["current_status"] = "debug"
        job["worker_finished"] = True

    headers = {'Content-Type': 'application/json',
            'Accept': 'application/json'}
    url = config.couchdb_url + job_doc
    body=json.dumps(job, separators=(',',':'))

    response = requests.put(url, headers=headers, data=body)
    if response.status_code == 201:
        return redirect(f"/job?job={job_doc}", code=302)
    else:
        return ("Failed to write to database: "+str(response.status_code)+" "+body)

# @app.route ("/dashboard")
# def dashboard():
#     #http://organon-front-03.emea.nutanix.com:3000/d/HH9HXBXZz/stargate?orgId=1&from={{job['series_start']}}&to={{job['series_end']}}&var-cluster={{job['cluster_uuid']}}
#     return render_template('dashboard.html', job = job)

@app.route ("/")
def job_list():
    couchdb = CouchDB()
    job_docs = couchdb.get_data('_design/doc1/_view/jobs_frontend', params = {'descending': 'true'})['rows']

    jobs_list = []

    for job_data in job_docs:
        # Transfer data from value and add ID
        job = job_data['value']
        job['_id'] = job_data['id']

        job['created_at_short'] = job['created_at'].split('.')[0].replace('T', ' ')

        # Create duration:
        if job.get('series_start') and job.get('series_end'):
            job['duration'] = round((job['series_end'] / 1000 - job['series_start'] / 1000) / 60)

        # Create clean dates from timestamp, this should be moved to JavaScript for easy local TZ.
        # Why does worker.py on he backend multiply these timestamps by 1000???
        if job.get('series_start'):
            job['series_start'] = datetime.fromtimestamp(job['series_start']/1000).strftime("%Y/%m/%d %H:%M:%S")

        if job.get('series_end'):
            job['series_end'] = datetime.fromtimestamp(job['series_end']/1000).strftime("%Y/%m/%d %H:%M:%S")

        job['current_status'] = job['current_status'].replace("_", " ").capitalize()
        jobs_list.append(job)

        print (job)

    return render_template('list_jobs.html', jobs = jobs_list)

@app.route ("/check_md5", methods=['POST'])
def check_md5():
    md5 = request.form.get('md5')
    if not md5:
        return "Missing m5", 400
    
    couchdb = CouchDB()
    jobs = couchdb.get_data("_design/doc1/_view/jobs_by_md5", params={"key": f'"{md5}"'})

    if not jobs:
        return "Empty", 500
    elif len(jobs['rows']) == 0:
        return "No records", 400
    else:
        return jobs['rows'][0]['id'], 200

@app.errorhandler(404)
def error_404(error):
    return render_template('error.html', error="This page doesn't exist"), 404

@app.errorhandler(500)
def error_500(error):
    uuid = uuid4()
    logging.critical(f"Logging error {uuid}")
    message = f'Have a look at this <a href="/debug/logs?error={uuid}"">log</a>, or visit Slack channel <a href="slack://channel?team=T0252CLM8&id=C01E4JY0P2P">#organon</a> and mention error code:<br > {uuid}'
    return render_template('error.html', error="There was a server error", extra=message), 500


if __name__ == '__main__':
    app.config['JSONIFY_PRETTYPRINT_REGULAR'] = True
    logging.info("Starting server...")
    app.run(host='0.0.0.0', debug=True)