import glob
import json
import logging
import os
from urllib.parse import quote

import requests


def create_latest_log():
    """Maintain a /mnt/temp-files/logs/latest.log symlink to the newest log file."""
    files = glob.glob("/mnt/temp-files/logs/*.log")
    if not files:
        return
    latest_name = os.path.basename(max(files, key=os.path.getctime))
    link_path = "/mnt/temp-files/logs/latest.log"
    if os.path.islink(link_path) or os.path.exists(link_path):
        os.remove(link_path)
    os.symlink(latest_name, link_path)


class CouchDB:
    """Minimal CouchDB client used by the front-end blueprints.

    SSL verification is disabled because the deployment uses a private CA;
    callers should still log meaningful errors on failure.
    """

    _HEADERS = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    def __init__(self):
        self.url = Config().couchdb_url
        logging.debug(self.url)

    def get_data(self, doc, params=None):
        url = self.url + quote(doc).strip("/")
        logging.debug(f"Fetching: {url} with: {params}")

        response = requests.get(url, headers=self._HEADERS, params=params, verify=False)

        if response.status_code == 200:
            entry = response.json()
        elif response.status_code == 404:
            logging.error(f"Failed to read from database: {response.status_code} {response.text}")
            return False
        else:
            logging.error(
                f"Failed to find record in database: {doc} "
                f"response code: {response.status_code} {response.text}"
            )
            return False

        if "error" in entry:
            logging.error(f"Failed to read from database: {entry['error']}")
            return False
        return entry

    def write_data(self, doc, data):
        url = self.url + doc
        body = json.dumps(data, separators=(",", ":"))
        response = requests.put(url, headers=self._HEADERS, data=body, verify=False)
        if response.status_code == 201:
            return True
        logging.error(f"Failed to write to database: {response.status_code} {body}")
        return False


class Config:
    """Front-end runtime configuration.

    Values are sourced from environment variables where possible so secrets
    don't have to live in source.  The defaults below match the in-cluster
    deployment.
    """

    def __init__(self):
        couchdb_url = os.environ.get(
            "ORGANON_COUCHDB_URL",
            "http://admin:JF%24nuYH9VivJjHmeZRks@couchdb:6984/organon/",
        )
        self.couchdb_url = couchdb_url.rstrip("/") + "/"

        self.grafana_url = os.environ.get(
            "ORGANON_GRAFANA_URL", "http://grafana:3000/api"
        )
        self.grafana_api_key = os.environ.get(
            "ORGANON_GRAFANA_API_KEY",
            "glsa_WA4su3pSCTqKBYJNGvLijHpwAh8xXq6K_c734dc25",
        )

        # S3 / Nutanix Objects credentials (for the file_fetch endpoint).
        self.objects_s3 = {
            "endpoint_url": os.environ.get(
                "ORGANON_OBJECTS_ENDPOINT",
                "https://organon-prod.organon-objects.emea.nutanix.com",
            ),
            "aws_access_key_id": os.environ.get(
                "ORGANON_OBJECTS_KEY", "KtVNPE9LYE42L8b5UX5xRwcYlNMB7QOW"
            ),
            "aws_secret_access_key": os.environ.get(
                "ORGANON_OBJECTS_SECRET", "dSa62mxeDO3D3xlvPPqMfDfuyiby2wgs"
            ),
            "verify": False,
        }
        self.objects_bucket = os.environ.get("ORGANON_OBJECTS_BUCKET", "organon-prod")
