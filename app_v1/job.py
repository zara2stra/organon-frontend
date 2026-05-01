from tools import CouchDB, Config
from datetime import datetime, timezone
from flask import Blueprint, render_template, request, redirect
import requests
import json
import time
import operator
import logging

job_route = Blueprint('job_route', __name__, template_folder="templates", static_folder="static")
couchdb = CouchDB()
config = Config()

@job_route.route ("/job")
def job():
    job_id = request.args.get("job")
    if not job_id:
        return render_template('error.html', error="You didn't tell me what job to look for"), 400

    job = couchdb.get_data(job_id)
    if not job:
        return render_template('error.html', error=f"That job doesn't exist", extra=job_id), 400

    job['created_at_short'] = job['created_at'].split('.')[0].replace('T', ' ')

    # Create clean dates from timestamp, this should be moved to JavaScript for easy local TZ.
    # Why does worker.py on he backend multiply these timestamps by 1000???
    if job.get('series_start'):
        job['prety_start'] = datetime.fromtimestamp(job['series_start']/1000).strftime("%Y/%m/%d %H:%M:%S")

    if job.get('series_end'):
        job['pretty_end'] = datetime.fromtimestamp(job['series_end']/1000).strftime("%Y/%m/%d %H:%M:%S")

    job['current_status'] = job['current_status'].replace("_", " ").capitalize()
    
    # Clean up the status history:
    job["pretty_status_history"] = []
    for status in job["status_history"]:
        job["pretty_status_history"].append({
            "change_time": datetime.fromtimestamp(status['change_time_unix']).strftime("%Y/%m/%d %H:%M:%S"),
            "new_status": status['new_status'].replace("_", " ").capitalize()
        })

    # Add transfer progress if status is copy_from_diamond
    if job["current_status"] == "Copy from diamond" and job.get("copy_progress"):
        job["current_status"] = f"{job['current_status']} {job['copy_progress']}%"

    if job["schema_version"] >= 3: 
        # Add zeus data
        status = job.get("parser_status")
        if status and "ParserZeus" in status and status['ParserZeus']['success_counter'] > 0:
            try:
                zeus, zeus_json = build_config(job_id)
            except Exception as e:
                logging.critical(f"Failed to parse Zeus data: {e}")
                zeus = False
                zeus_json = False
        else:
            zeus = False
            zeus_json = False
        return render_template('job_v3.html', job=job, disabled=disabled_menus(job_id), zeus=zeus, zeus_json=zeus_json)
    else:
        return render_template('job.html', job=job, disabled=disabled_menus(job_id))


@job_route.route ("/job/initiator")
def initiator():
    job_id = request.args.get("job")
    if not job_id:
        return(400)

    job = couchdb.get_data(job_id)
    if not job:
        return render_template('error.html', error=f"That job doesn't exist", extra=job_id), 400

    if not job.get("initiator_table") or len(job['initiator_table']) < 1:
        return render_template('error.html', error=f"That job doesn't have any initiator data", extra=job_id), 400

    initiators = []
    for name, initiator in job['initiator_table'].items():
        url = ""
        for vdisk in initiator:
            url = f"{url}&var-group={vdisk}"
        initiators.append({
            "name": name,
            "url": url
        })
    
    return render_template('job_initiator.html', initiators=initiators, job=job, disabled=disabled_menus(job_id))

@job_route.route ("/job/logs")
def logs():
    job_id = request.args.get("job")
    if not job_id:
        return render_template('error.html', error="You didn't tell me what job to look for"), 400

    job = couchdb.get_data(job_id)
    if not job:
        return render_template('error.html', error=f"That job doesn't exist", extra=job_id), 400
    
    
    if not job["assigned_worker"]:
        return render_template('error.html', error=f"No worker has been assigned to this job", extra=job_id), 400
    worker = couchdb.get_data(job["assigned_worker"])

    job_uuid = job["_id"].split(":")[1]
    url = f"{worker['log_url'].rstrip('/')}/{job_uuid}.log"

    try: 
        response = requests.get(url)
    except:
        return render_template('error.html', error=f"I can't connect to this worker", extra=worker["_id"]), 400
    if not response.status_code == 200:
        return render_template('error.html', error=f"I can't find any logs for this job", extra=job_id), 400

    html = []
    for line in response.text.split("\n"):
        # Remove the couchDB password if it's exposed:
        line = line.replace("uB83zTiLcSGf4J", "xxxxxx")
        if "INFO pid" in line:
            style = "background-color: #bde9ba;"
        elif "WARNING pid" in line:
            style = "background-color: #FFFF00;"
        elif "ERROR pid" in line:
            style = "background-color: #FFA500;"
        elif "CRITICAL pid" in line:
            style = "background-color: #FF0000; color: white;"
        else:
            style = ""
        html.append(f"<tr><td style=\"{style}\">{line}</td></tr>")

    return render_template('job_logs.html', job=job, logs = "\n".join(html), disabled=disabled_menus(job_id))

@job_route.route ("/job/config")
def job_config():
    job_id = request.args.get("job")
    if not job_id:
        return render_template('error.html', error="You didn't tell me what job to look for"), 400

    zeus = couchdb.get_data(job_id + "/zeus.json")
    job = couchdb.get_data(job_id)
    if not job:
        return render_template('error.html', error=f"That job doesn't exist", extra=job_id), 400
    elif not job.get('_attachments', {}).get('zeus.json'):
        return render_template('error.html', error=f"That job doesn't have any configuration data", extra=job_id), 400
    
    clean = {}

    # Create block unit list:
    clean['blocks'] = {}
    for block in zeus['rackable_unit_list']:
        clean['blocks'][block['rackable_unit_uuid']] = {
            'model': block['rackable_unit_model_name'],
            'serial': block['rackable_unit_serial']
        }
    # Create node list:
    clean['nodes'] = {}
    for node in zeus['node_list']:
        clean['nodes'][node['uuid']] = {
            "id": node['service_vm_id'],
            "ip": node['service_vm_external_ip'],
            "position": node['node_position'],
            "host": node['hypervisor_key'],
            "memory": int(node['cvm_resource_state']['memory_mb'] / 1000),
            "type": node['node_type'].lstrip("k"),
            "model": clean['blocks'][node['rackable_unit_uuid']]['model'],
            "disks": {},
            "disk_strings": []
        }

    # Add disks to node list:
    for disk in zeus['disk_list']:
        node = clean['nodes'][disk['node_uuid']]['disks']
        size = int(disk['disk_size'] / 1000 / 1000 / 1000)
        tier = disk['storage_tier']
        if not disk['storage_tier'] in node:
            node[tier] = [size]
        else:
            node[tier].append(size)

    # Create disk string:
    for node in clean['nodes'].values():
        for tier, disks in node['disks'].items():
            sizes = ""
            for disk in disks:
                if disk > 1000:
                    sizes = sizes + f"{disk / 1000:.1f}TB "                
                else:
                    sizes = sizes + f"{disk}GB "
            # Add comma's to the size list.
            sizes = sizes.rstrip().replace("GB ", "GB, ").replace("TB ", "TB, ")
            node['disk_strings'].append({
                "tier": tier,
                "count": len(disks),
                "sizes": sizes
            })
        node['disk_strings'].sort(key=operator.itemgetter('tier'))

    # Create container list
    clean['containers'] = []
    for container in zeus['container_list']:
        if isinstance(container['params'], list):
            params = container['params'][0]
        else:
            params = container['params']

        clean['containers'].append({
            "name": container['container_name'],
            "id": container['container_id'],
            "rf": params.get('replication_factor', 'Unknown'),
            "compression": params.get('compression_type', 'False').lstrip("k"),
            "dedupe_cache": params.get('fingerprint_on_write', 'False'),
            "dedupe_content": params.get('data_contraction_policy', {}).get('on_disk_dedup_policy', 'False').lstrip("k").replace('Off','False'),
            "erasure_coding": params.get('erasure_code', 'False'),
            "aes": params.get('aes_enabled', 'False')
        })

        # Fix erasure coding
        if not clean['containers'][-1]['erasure_coding'] == "False":
            clean['containers'][-1]['erasure_coding'] = f"True ({clean['containers'][-1]['erasure_coding']})"

        # Add compression delay
        delay = params.get('data_contraction_policy', {}).get('dedup_compress_delay_secs')
        if delay and isinstance(delay, int):
            delay = round(delay / 60)
            clean['containers'][-1]['compression'] = f"{clean['containers'][-1]['compression']} (delay: {delay} min)"

    clean['containers'].sort(key=operator.itemgetter('name'))

    # Create cluster information
    aos_release = zeus.get('release_version')
    if len(aos_release.split('-')) == 6 and len(aos_release.split('-')[3].split(".")) > 1:
        aos_release = aos_release.split('-')[3]

    clean['cluster'] = {
        'Basic information': {
            'Cluster Name': zeus.get('cluster_name', 'Unknown'),
            'Cluster ID': zeus.get('cluster_id', 'Unknown'),
            'Cluster UUID': zeus.get('cluster_uuid', 'Unknown')
        },
        'Configuration information': {
            'AOS release': aos_release,
            'Time zone': zeus.get('timezone', 'Unknown')
        },
        'Hardware count': {
            'No. of Racks': len(zeus.get('rack_list', [])),
            'No. of Blocks': len(zeus.get('rackable_unit_list', [])),
            'No. of Nodes': len(zeus.get('node_list', []))
        }
    }

    clean['cluster_uuid'] = zeus.get('cluster_uuid', 'Unknown')

    return render_template('job_config.html', job=job, zeus=clean, zeus_json=json.dumps(zeus), disabled=disabled_menus(job_id))

def build_config(job_id):
    zeus = couchdb.get_data(job_id + "/zeus.json")
    job = couchdb.get_data(job_id)

    clean = {}

    # Create block unit list:
    clean['blocks'] = {}
    # If rackable_unit_list is a dict, convert it into a list
    if isinstance(zeus.get('rackable_unit_list'), dict):
        zeus['rackable_unit_list'] = [zeus['rackable_unit_list']]
    for block in zeus.get('rackable_unit_list', []):
        clean['blocks'][block.get('rackable_unit_uuid')] = {
            'model': block.get('rackable_unit_model_name'),
            'serial': block.get('rackable_unit_serial')
        }
    # Create node list:
    clean['nodes'] = {}
    # If node_list is a dict, convert it into a list
    if isinstance(zeus.get('node_list'), dict):
        zeus['node_list'] = [zeus['node_list']]
    for node in zeus.get('node_list', {}):
        clean['nodes'][node['uuid']] = {
            "id": node.get('service_vm_id'),
            "ip": node.get('service_vm_external_ip'),
            "position": node.get('node_position'),
            "host": node.get('hypervisor_key'),
            "memory": int(node.get('cvm_resource_state').get('memory_mb') / 1000),
            "type": node.get('node_type').lstrip("k"),
            "model": clean['blocks'][node.get('rackable_unit_uuid')].get('model'),
            "disks": {},
            "disk_strings": []
        }

    # Add disks to node list:
    for disk in zeus.get('disk_list', []):
        node = clean['nodes'].get(disk.get('node_uuid', {}),{}).get('disks', {})
        size = int(disk.get('disk_size') / 1000 / 1000 / 1000)
        tier = disk.get('storage_tier')
        if not disk.get('storage_tier') in node:
            node[tier] = [size]
        else:
            node[tier].append(size)

    # Create disk string:
    for node in clean['nodes'].values():
        for tier, disks in node['disks'].items():
            sizes = ""
            for disk in disks:
                if disk > 1000:
                    sizes = sizes + f"{disk / 1000:.1f}TB "                
                else:
                    sizes = sizes + f"{disk}GB "
            # Add comma's to the size list.
            sizes = sizes.rstrip().replace("GB ", "GB, ").replace("TB ", "TB, ")
            node['disk_strings'].append({
                "tier": tier,
                "count": len(disks),
                "sizes": sizes
            })
        node['disk_strings'].sort(key=operator.itemgetter('tier'))

    # Create container list
    clean['containers'] = []
    # If container_list is a dict, convert it into a list
    if isinstance(zeus.get('container_list'), dict):
        zeus['container_list'] = [zeus['container_list']]
    for container in zeus['container_list']:
        if isinstance(container['params'], list):
            params = container['params'][0]
        else:
            params = container['params']

        clean['containers'].append({
            "name": container['container_name'],
            "id": container['container_id'],
            "rf": params.get('replication_factor', 'Unknown'),
            "compression": params.get('compression_type', 'False').lstrip("k"),
            "dedupe_cache": params.get('fingerprint_on_write', 'False'),
            "dedupe_content": params.get('data_contraction_policy', {}).get('on_disk_dedup_policy', 'False').lstrip("k").replace('Off','False'),
            "erasure_coding": params.get('erasure_code', 'False'),
            "aes": params.get('aes_enabled', 'False')
        })

        # Fix erasure coding
        if not clean['containers'][-1]['erasure_coding'] == "False":
            clean['containers'][-1]['erasure_coding'] = f"True ({clean['containers'][-1]['erasure_coding']})"

        # Add compression delay
        delay = params.get('data_contraction_policy', {}).get('dedup_compress_delay_secs')
        if delay and isinstance(delay, int):
            delay = round(delay / 60)
            clean['containers'][-1]['compression'] = f"{clean['containers'][-1]['compression']} (delay: {delay} min)"

    clean['containers'].sort(key=operator.itemgetter('name'))

    # Create cluster information
    aos_release = zeus.get('release_version')
    if len(aos_release.split('-')) == 6 and len(aos_release.split('-')[3].split(".")) > 1:
        aos_release = aos_release.split('-')[3]

    clean['cluster'] = {
        'Basic information': {
            'Cluster Name': zeus.get('cluster_name', 'Unknown'),
            'Cluster ID': zeus.get('cluster_id', 'Unknown'),
            'Cluster UUID': zeus.get('cluster_uuid', 'Unknown')
        },
        'Configuration information': {
            'AOS release': aos_release,
            'Time zone': zeus.get('timezone', 'Unknown')
        },
        'Hardware count': {
            'No. of Racks': len(zeus.get('rack_list', [])),
            'No. of Blocks': len(zeus.get('rackable_unit_list', [])),
            'No. of Nodes': len(zeus.get('node_list', []))
        }
    }

    clean['cluster_uuid'] = zeus.get('cluster_uuid', 'Unknown')

    return clean, json.dumps(zeus)



@job_route.route ("/job/rerun")
def rerun():
    job_id = request.args.get("job")
    force = request.args.get("force")
    if not job_id:
        return render_template('error.html', error="You didn't tell me what job to look for"), 400

    job = couchdb.get_data(job_id)
    if not job:
        return render_template('error.html', error=f"That job doesn't exist", extra=job_id), 400
    
    if not force == "true":
            return render_template('job_rerun.html', job=job, disabled=disabled_menus(job_id))


    time_human = datetime.now(tz=timezone.utc).isoformat()
    time_unix = int(time.time())

    # Create new structure
    new_job = {
        "_id": job['_id'],
        "_rev": job['_rev'],
        "type": "job",
        "schema_version": 3,
        "current_status": "re-run",
        "worker_finished": False,
        "created_at": job['created_at'],
        "created_at_unix": job['created_at_unix'],
        "created_by": job['created_by'],
        "created_by_user": job.get('created_by_user', "Unknown"),
        "last_modified_at": time_human,
        "last_modified_at_unix": time_unix,
        "last_modified_by": "rerunner",
        "status_history": job["status_history"],
        "assigned_worker": job["assigned_worker"],
        "attempts": 0,
    }

    # Update job history
    new_job['status_history'] = [{
                "previous_status": job["current_status"],
                "new_status": "rerun",
                "change_time": time_human,
                "change_time_unix": time_unix,
                "change_by": "rerunner"
    }] + job["status_history"]

    # Add source location if it exists: - This should only ever happen if a source file couldn't be copied
    if job.get('source_location'):
        new_job['source_location'] = job["source_location"]

    # Add source
    if "source_diamond" in job:
        new_job["source_diamond"] = job["source_diamond"]
    if "source_http" in job:
        new_job["source_http"] = job["source_http"]

    # Add original name
    if job.get("source_original_name"):
        new_job["source_original_name"] = job["source_original_name"]
    else:
        new_job["source_original_name"] = "Unknown"

    headers = {'Content-Type': 'application/json',
            'Accept': 'application/json'}
    url = config.couchdb_url + job_id
    body=json.dumps(new_job, separators=(',',':'))

    response = requests.put(url, headers=headers, data=body)
    if response.status_code == 201:
        return redirect(f"/job?job={job_id}", code=302)
    else:
        return ("Failed to write to database: "+str(response.status_code)+" "+body)

@job_route.route ("/job/alldashboards")
def alldashboards():

    job_id = request.args.get("job")
    if not job_id:
        return(400)

    job = couchdb.get_data(job_id)
    if not job:
        return render_template('error.html', error=f"That job doesn't exist", extra=job_id), 400

    # Set configuration:
    grafana_url = "http://grafana:3000/api"
    grafana_api_key = "glsa_WA4su3pSCTqKBYJNGvLijHpwAh8xXq6K_c734dc25"

    # Call Grafana API

    api = "/search"

    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'Authorization': f'Bearer {grafana_api_key}'
        }

    params = {"query": "%", "type": "dash-db"}

    response = requests.get(grafana_url+api, headers=headers, params=params)
    if response.status_code == 200:
        dashboards = json.loads(response.text)
   
    dash_struct = {}
    for dash in dashboards:
        # Check if it's builtin and skip if so
        if "builtin" in dash["tags"]:
            continue
        
        # Split off useful data
        folder = dash["folderTitle"]
        data = {
            "name": dash["title"],
            "url": dash["url"]
        }
        if not folder in dash_struct.keys():
            dash_struct[folder] = [data]
        else:
            dash_struct[folder].append(data)

    return render_template('alldashboards.html', job=job, disabled=disabled_menus(job_id), dashboards=dash_struct)

@job_route.route('/job/<job_id>/filebrowser')
def filebrowser(job_id):
    job = couchdb.get_data(job_id)
    zeus = couchdb.get_data(job_id + "/zeus.json")
    cvms = []
    for node in zeus['node_list']:
        cvms.append(node['service_vm_external_ip'])

    if not job.get('_attachments', {}).get('objects.json'):
        return render_template('error.html', error=f"That job doesn't have any objects data", extra=job_id), 400
    
    file_types = job.get('objects_filetypes')
    
    # Sort the data
    file_types.sort()
    cvms.sort()

    return render_template(
        'job_filebrowser.html', 
        job=job, 
        cvms=cvms,
        disabled=disabled_menus(job_id), 
        file_types=file_types
    )

def disabled_menus(job_id):
    if not job_id:
        return(400)

    job = couchdb.get_data(job_id)
    # Create dict with hidden items:
    disabled = {
        "grafana": "disabled",
        "config": "disabled",
        "logs": "disabled",
        "initiator": "disabled",
        "objects": "disabled"
    }

    # If the jobs is archived, stop right here.
    if job["current_status"] == "archived":
        return disabled
    if job["assigned_worker"]:
        disabled["logs"] = ""
    
    # Check if 'available_data' list is available (schema version 2):
    if job["schema_version"] == 2 and isinstance(job.get("available_data"), list):
        logging.debug("Found V2 schema")
        if "2009_v1" in job["available_data"] and "2009_vdisk_stats_v1" in job["available_data"]: 
            disabled["grafana"] = ""
        if "zeus_v2" in job["available_data"]:
            disabled["config"] = ""
        if job.get("initiator_table") and len(job['initiator_table']) > 0:
            disabled["initiator"] = ""

    # Check if 'parser_status' list is available (schema version 3):
    if job["schema_version"] == 3 and isinstance(job.get("parser_status"), dict):
        logging.debug("Found V3 schema")
        status = job["parser_status"]
        if "Parser2009" in status and status['Parser2009']['success_counter'] > 0:
            disabled["grafana"] = ""
        if "ParserObjectsUpload" in status and status['ParserObjectsUpload']['success_counter'] > 0:
            disabled["objects"] = ""
        
    return disabled