#!/usr/bin/env python3
"""Deploy DOMserver pod. Reads MYSQL_HOST from domjudge.env; appends DOMSERVER_POD_ID, DOMSERVER_API_URL."""

import os
import sys

from api_client import CloudType, ComputeType, RunPodAPIClient

from deploy_common import load_dotenv, read_domjudge_env, required


def main() -> None:
    load_dotenv()
    prev = read_domjudge_env()
    mysql_host = prev.get("MYSQL_HOST") or os.environ.get("MYSQL_HOST")
    if not mysql_host and prev.get("MYSQL_POD_ID"):
        mysql_host = f"{prev['MYSQL_POD_ID']}.runpod.internal"
    if not mysql_host:
        print("Missing MYSQL_HOST or MYSQL_POD_ID (run deploy_mysql.py first or set env)", file=sys.stderr)
        sys.exit(1)

    api_key = required("RUNPOD_API_KEY")
    mysql_password = required("MYSQL_PASSWORD")
    mysql_database = os.environ.get("MYSQL_DATABASE", "domjudge")
    mysql_user = os.environ.get("MYSQL_USER", "domjudge")
    domserver_image = os.environ.get("DOMJUDGE_DOMSERVER_IMAGE", "domjudge/domserver:latest")
    domserver_cpu = os.environ.get("DOMJUDGE_DOMSERVER_CPU", "cpu3-4-8")

    client = RunPodAPIClient(api_key=api_key)
    print("Creating DOMserver pod...")
    domserver = client.create_pod(
        image=domserver_image,
        name="domjudge-domserver",
        compute_type=ComputeType.CPU,
        cpu_instance_id=domserver_cpu,
        global_networking=True,
        cloud_type=CloudType.SECURE,
        env_vars={
            "MYSQL_HOST": mysql_host,
            "MYSQL_DATABASE": mysql_database,
            "MYSQL_USER": mysql_user,
            "MYSQL_PASSWORD": mysql_password,
        },
        ports="80/http,22/tcp",
    )
    domserver_pod_id = domserver.pod_id
    domserver_api_url = f"http://{domserver_pod_id}.runpod.internal/api"
    print(f"DOMserver pod: {domserver_pod_id}")

    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "domjudge.env")
    with open(env_path, "a", encoding="utf-8") as f:
        f.write(f"DOMSERVER_POD_ID={domserver_pod_id}\n")
        f.write(f"DOMSERVER_API_URL={domserver_api_url}\n")
    print(f"Updated {env_path}")


if __name__ == "__main__":
    main()
