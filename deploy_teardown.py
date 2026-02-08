#!/usr/bin/env python3
"""Delete pods from a previous deploy. Reads pod IDs from domjudge.env."""

import os
import sys

from api_client import RunPodAPIClient

from deploy_common import load_dotenv, read_domjudge_env, required


def main() -> None:
    load_dotenv()
    api_key = required("RUNPOD_API_KEY")
    prev = read_domjudge_env()
    if not prev:
        print("domjudge.env not found or empty; nothing to delete.", file=sys.stderr)
        sys.exit(0)

    client = RunPodAPIClient(api_key=api_key)
    to_delete: list[str] = []

    if prev.get("JUDGEHOST_POD_IDS"):
        to_delete.extend(p.strip() for p in prev["JUDGEHOST_POD_IDS"].split(",") if p.strip())
    if prev.get("DOMSERVER_POD_ID"):
        to_delete.append(prev["DOMSERVER_POD_ID"].strip())
    if prev.get("MYSQL_POD_ID"):
        to_delete.append(prev["MYSQL_POD_ID"].strip())

    if not to_delete:
        print("No pod IDs found in domjudge.env.")
        sys.exit(0)

    for pod_id in to_delete:
        print(f"Deleting pod {pod_id}...")
        try:
            client.delete_pod(pod_id)
            print(f"  deleted {pod_id}")
        except Exception as e:
            print(f"  failed {pod_id}: {e}", file=sys.stderr)

    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "domjudge.env")
    if os.path.isfile(env_path):
        os.remove(env_path)
        print(f"Removed {env_path}")


if __name__ == "__main__":
    main()
