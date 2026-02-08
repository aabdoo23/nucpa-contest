"""Shared helpers for deploy scripts."""
import os
import sys


def load_dotenv() -> None:
    """Load .env from script dir or cwd into os.environ."""
    for path in (os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"), ".env"):
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, _, v = line.partition("=")
                        k, v = k.strip(), v.strip()
                        if k and k not in os.environ:
                            os.environ[k] = v
            return


def required(key: str) -> str:
    v = os.environ.get(key)
    if not v:
        print(f"Missing required env: {key}", file=sys.stderr)
        sys.exit(1)
    return v


def read_domjudge_env() -> dict[str, str]:
    """Read domjudge.env (KEY=VALUE per line) into a dict."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "domjudge.env")
    if not os.path.isfile(path):
        return {}
    out: dict[str, str] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and "=" in line:
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip()
    return out

