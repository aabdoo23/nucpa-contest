#!/usr/bin/env python3
"""Deploy MySQL pod for DOMjudge. Writes MYSQL_POD_ID and MYSQL_HOST to domjudge.env."""

import os

from api_client import CloudType, ComputeType, RunPodAPIClient

from deploy_common import load_dotenv, required


def main() -> None:
    load_dotenv()
    api_key = required("RUNPOD_API_KEY")
    network_volume_id = required("RUNPOD_NETWORK_VOLUME_ID")
    mysql_root_password = required("MYSQL_ROOT_PASSWORD")
    mysql_password = required("MYSQL_PASSWORD")
    mysql_database = os.environ.get("MYSQL_DATABASE", "domjudge")
    mysql_user = os.environ.get("MYSQL_USER", "domjudge")
    mysql_cpu = os.environ.get("DOMJUDGE_MYSQL_CPU", "cpu3-4-16")

    client = RunPodAPIClient(api_key=api_key)
    print("Creating MySQL pod...")
    pod = client.create_pod(
        image="mysql:8",
        name="domjudge-mysql",
        compute_type=ComputeType.CPU,
        cpu_instance_id=mysql_cpu,
        network_volume_id=network_volume_id,
        volume_mount_path="/var/lib/mysql",
        global_networking=True,
        cloud_type=CloudType.SECURE,
        env_vars={
            "MYSQL_ROOT_PASSWORD": mysql_root_password,
            "MYSQL_DATABASE": mysql_database,
            "MYSQL_USER": mysql_user,
            "MYSQL_PASSWORD": mysql_password,
        },
        ports="3306/tcp",
    )
    pod_id = pod.pod_id
    print(f"MySQL pod: {pod_id}")

    print("Waiting for MySQL to be running...")
    client.wait_until_running(pod_id)
    info = client.get_pod(pod_id)
    print(info)
    mysql_host = info.ip_address or f"{pod_id}.runpod.internal"
    print(f"MySQL host: {mysql_host}")

    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "domjudge.env")
    with open(env_path, "w", encoding="utf-8") as f:
        f.write(f"MYSQL_POD_ID={pod_id}\n")
        f.write(f"MYSQL_HOST={mysql_host}\n")
    print(f"Wrote {env_path}")


if __name__ == "__main__":
    main()
