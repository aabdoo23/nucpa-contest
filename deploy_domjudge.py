#!/usr/bin/env python3
"""Run all three deploy steps in order: MySQL -> DOMserver -> Judgehosts."""

import os
import subprocess
import sys


def main() -> None:
    root = os.path.dirname(os.path.abspath(__file__))
    for name in ("deploy_mysql", "deploy_domserver", "deploy_judgehosts"):
        path = os.path.join(root, f"{name}.py")
        r = subprocess.run([sys.executable, path], check=False, cwd=root)
        if r.returncode != 0:
            sys.exit(r.returncode)
    print("\n--- Deployment complete ---")


if __name__ == "__main__":
    main()
