#!/usr/bin/env python3
"""Deploy Judgehost pods. Reads DOMSERVER_API_URL from domjudge.env; appends JUDGEHOST_POD_IDS."""

import os
import sys

from api_client import CloudType, ComputeType, RunPodAPIClient

from deploy_common import load_dotenv, read_domjudge_env, required


def main() -> None:
    load_dotenv()
    prev = read_domjudge_env()
    domserver_api_url = prev.get("DOMSERVER_API_URL") or os.environ.get("DOMSERVER_API_URL")
    if not domserver_api_url and prev.get("DOMSERVER_POD_ID"):
        domserver_api_url = f"http://{prev['DOMSERVER_POD_ID']}.runpod.internal/api"
    if not domserver_api_url:
        print("Missing DOMSERVER_API_URL or DOMSERVER_POD_ID (run deploy_domserver.py first or set env)", file=sys.stderr)
        sys.exit(1)

    api_key = required("RUNPOD_API_KEY")
    network_volume_id = required("RUNPOD_NETWORK_VOLUME_ID")
    judgehost_password = required("DOMJUDGE_JUDGEHOST_PASSWORD")
    judgehost_count = int(os.environ.get("DOMJUDGE_JUDGEHOST_COUNT", "2"))
    judgehost_cpu = os.environ.get("DOMJUDGE_JUDGEHOST_CPU", "cpu3-2-4")
    judgehost_user = os.environ.get("DOMJUDGE_JUDGEHOST_USER", "judgehost")
    judgehost_image = os.environ.get("DOMJUDGE_JUDGEHOST_IMAGE", "domjudge/judgehost:latest")

    client = RunPodAPIClient(api_key=api_key)
    judgehost_pod_ids: list[str] = []
    for i in range(judgehost_count):
        print(f"Creating Judgehost {i + 1}/{judgehost_count}...")
        resp = client.create_pod(
            image=judgehost_image,
            name=f"domjudge-judgehost-{i + 1}",
            compute_type=ComputeType.CPU,
            cpu_instance_id=judgehost_cpu,
            network_volume_id=network_volume_id,
            volume_mount_path="/chroot",
            global_networking=True,
            cloud_type=CloudType.SECURE,
            env_vars={
                "DOMJUDGE_API_URL": domserver_api_url,
                "DOMJUDGE_JUDGEHOST_USER": judgehost_user,
                "DOMJUDGE_JUDGEHOST_PASSWORD": judgehost_password,
            },
            ports="22/tcp",
        )
        judgehost_pod_ids.append(resp.pod_id)

    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "domjudge.env")
    with open(env_path, "a", encoding="utf-8") as f:
        f.write("JUDGEHOST_POD_IDS=" + ",".join(judgehost_pod_ids) + "\n")
    print(f"Judgehosts: {judgehost_pod_ids}")
    print(f"Updated {env_path}")


if __name__ == "__main__":
    main()
