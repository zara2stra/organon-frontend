from tools import CouchDB, Config
from datetime import datetime, timezone
from flask import Blueprint, render_template, request, redirect
import requests
import json
import time
import operator
import glob

debug_route = Blueprint('debug_route', __name__, template_folder="templates", static_folder="static")
couchdb = CouchDB()
config = Config()

@debug_route.route ("/debug/logs", methods=['GET', 'POST'])
def logs():
    # if request.method == 'GET':
    #     return render_template('debug_logs.html')
    error_id = request.args.get("error")
    files = glob.glob('/mnt/temp-files/logs/*.log')
    for file_name in files:
        with open(file_name) as file:
            tmp = file.read()
            if "Logging error " + error_id in tmp:
                data = tmp
                break
    
    lines = data.split("\n")
    for i in range(0, len(lines)-1):
        if error_id in lines[i]:
            data = lines[i-100:i+1000]

    html = []
    for line in data:
        if "Logging error " + error_id in line:
            style = "background-color: #ff00c1;"
        elif "INFO" in line:
            style = "background-color: #bde9ba;"
        elif "WARNING" in line:
            style = "background-color: #FFFF00;"
        elif "ERROR" in line:
            style = "background-color: #FFA500;"
        elif "CRITICAL" in line:
            style = "background-color: #FF0000; color: white;"
        elif error_id in line:
            style = "background-color: #ff00c1;"
        else:
            style = ""
        html.append(f"<tr><td style=\"{style}\"><pre>{line}</pre></td></tr>")
    
    return render_template('job_logs.html', job={'_id': "Error: "+ error_id}, logs = "\n".join(html))


@debug_route.route ("/debug/raise")
def raise_fault():
    raise RuntimeError("Exception raised as requested")