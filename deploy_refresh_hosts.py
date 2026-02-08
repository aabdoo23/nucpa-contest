#!/usr/bin/env python3
"""Refresh MYSQL_HOST and DOMSERVER_API_URL in domjudge.env from current pod public IPs."""

import os
import sys

from api_client import RunPodAPIClient

from deploy_common import load_dotenv, read_domjudge_env, required


def main() -> None:
    load_dotenv()
    api_key = required("RUNPOD_API_KEY")
    prev = read_domjudge_env()
    if not prev:
        print("domjudge.env not found or empty.", file=sys.stderr)
        sys.exit(1)

    client = RunPodAPIClient(api_key=api_key)
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "domjudge.env")
    overrides: dict[str, str] = {}

    if prev.get("MYSQL_POD_ID"):
        try:
            info = client.get_pod(prev["MYSQL_POD_ID"].strip())
            if info.ip_address:
                overrides["MYSQL_HOST"] = info.ip_address
        except Exception as e:
            print(f"Warning: could not get MySQL pod IP: {e}", file=sys.stderr)
    if prev.get("DOMSERVER_POD_ID"):
        try:
            info = client.get_pod(prev["DOMSERVER_POD_ID"].strip())
            if info.ip_address:
                overrides["DOMSERVER_API_URL"] = f"http://{info.ip_address}/api"
        except Exception as e:
            print(f"Warning: could not get DOMserver pod IP: {e}", file=sys.stderr)

    if not overrides:
        print("No pod IPs available to update.")
        return

    with open(env_path, "w", encoding="utf-8") as f:
        for k, v in prev.items():
            f.write(f"{k}={overrides.get(k, v)}\n")
    print("Updated", env_path, "with:", ", ".join(f"{k}={v}" for k, v in overrides.items()))


if __name__ == "__main__":
    main()
