from uuid import uuid4
import time
from datetime import datetime, timezone
import requests
import json
import sys
import os
import subprocess

# Disable SSL nagging:
requests.packages.urllib3.disable_warnings(requests.packages.urllib3.exceptions.InsecureRequestWarning)

if not len(sys.argv) == 2:
    print ("Specify a collect_perf bundle as a parameter")
    print ()
    sys.exit()
elif not os.path.isfile(sys.argv[1]):
    print ("File does not exist")
    print ()
    sys.exit()

file_name = os.path.abspath(sys.argv[1])
my_name = "diamond_cli"

print("Creating MD5 checksum to avoid duplicate jobs...")

# Create MD5 checksum and compare against DB:
process = subprocess.run(['/usr/bin/md5sum', file_name],
                         stdout=subprocess.PIPE,
                         universal_newlines=True)
md5sum = process.stdout.split()[0]


# response = requests.post('https://10.66.40.38/check_md5', data = {'md5':md5sum}, verify=False)
# if response.status_code == 200:
#   print(f"\nDuplicate job found. You can access it from here: http://organon.emea.nutanix.com/job?job={response.text}")
#   sys.exit(0)

time_human = datetime.now(tz=timezone.utc).isoformat()
time_unix = int(time.time())
uuid = uuid4()
job_doc = f"job:{uuid}"

job = {
  "_id": job_doc,
  "type": "job",
  "schema_version": 3,
  "current_status": "created",
  "worker_finished": False,
  "created_at": time_human,
  "created_at_unix": time_unix,
  "created_by": my_name,
  "created_by_user": os.getlogin(),
  "last_modified_at": time_human,
  "last_modified_at_unix": time_unix,
  "last_modified_by": my_name,
  "source_diamond": file_name,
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

headers = {'Content-Type': 'application/json',
          'Accept': 'application/json'}
url = "https://organon:uB83zTiLcSGf4J@10.66.40.38:6984/organon/" + job_doc
body=json.dumps(job, separators=(',',':'))

response = requests.put(url, headers=headers, data=body, verify=False)
if response.status_code == 201:
   print (f"\nSuccessfully created: {job_doc}, follow its progress here: http://organon-front-03.emea.nutanix.com/job?job={job_doc}")
else:
   print ("\nFailed to write to database: "+str(response.status_code)+" "+body)