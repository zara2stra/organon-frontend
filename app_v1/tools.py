import logging
import requests
import json
from urllib.parse import quote
import glob
import os

def create_latest_log():
    list_of_files = glob.glob('/mnt/temp-files/logs/*.log')
    latest_file = max(list_of_files, key=os.path.getctime).split('/')[-1]
    os.remove("/mnt/temp-files/logs/latest.log") 
    os.symlink(latest_file, "/mnt/temp-files/logs/latest.log")

class CouchDB:
    def __init__(self):
        config = Config()
        self.url = config.couchdb_url
        logging.debug(self.url)

    def get_data(self, doc, params=False):
        headers = {'Content-Type': 'application/json',
                  'Accept': 'application/json'}
        url = self.url + quote(doc).strip('/')
        logging.debug(f'Fetching: {url} with: {params}')

        if params:
            response = requests.get(url, headers=headers, params=params, verify=False)
        else:
            response = requests.get(url, headers=headers, verify=False)

        entry=dict()
        if response.status_code == 200:
           entry=json.loads(response.text)
        elif response.status_code == 404:
           logging.error(f"Failed to read from database: {response.status_code} {response.text}")
           return False
        else:
           logging.error(f"Failed to find record in database: {doc} response code: {response.status_code} {response.text}")
           return False

        if 'error' in entry:
            logging.error(f"Failed to read from database: {entry['error']}")
            return False
        else:
            #logging.debug("Successfully read from database: "+response.text)
            return entry

    def write_data(self, doc, data):
        headers = {'Content-Type': 'application/json',
                  'Accept': 'application/json'}
        url = self.url + doc
        body=json.dumps(data, separators=(',',':'))
        response = requests.put(url, headers=headers, data=body, verify=False)
        if response.status_code == 201:
           #logging.debug("Successfully wrote to DB: "+body)
           return True
        else:
           logging.error("Failed to write to database: "+str(response.status_code)+" "+body)
           return False

class Config:
    def __init__(self):
        self.couchdb_url = 'http://admin:JF%24nuYH9VivJjHmeZRks@couchdb:6984/organon/'.rstrip("/") + "/"