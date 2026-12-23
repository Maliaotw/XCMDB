"""Shared bits for sim_seed / sim_drift: where the simulators are and how to reach them."""

import os
import ssl
import time

import requests

MOTO = os.environ.get("SIM_MOTO_ENDPOINT", "http://moto:5000")
VCSIM = os.environ.get("SIM_VCSIM_ENDPOINT", "vcsim:8989")
ALIYUN = os.environ.get("SIM_ALIYUN_ENDPOINT", "http://aliyun-sim:9000")
REDFISH = os.environ.get("SIM_REDFISH_ENDPOINT", "http://redfish:8000")
AWS_REGIONS = ["ap-northeast-1", "ap-southeast-1"]
SIM_TAG = "xcmdb-sim"


def boto(service, region):
    import boto3

    return boto3.client(
        service,
        region_name=region,
        endpoint_url=MOTO,
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def vcsim():
    from pyVim.connect import SmartConnect

    host, _, port = VCSIM.partition(":")
    return SmartConnect(
        host=host, port=int(port or 443), user="user", pwd="pass", sslContext=ssl._create_unverified_context()
    )


def wait_for(name, check, timeout=90):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            check()
            return
        except Exception as exc:  # noqa: BLE001 — anything means "not up yet"
            last = exc
            time.sleep(1)
    raise SystemExit(f"{name} 沒有起來：{last}")


def http_ok(url):
    def check():
        requests.get(url, timeout=2).raise_for_status()

    return check
