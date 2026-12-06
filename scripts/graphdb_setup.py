#!/usr/bin/env python3
"""Create the GraphDB repository KG_sparql loads its graphs into, if it does not exist, and check that it answers.

    docker compose -f deploy/graphdb/compose.yml up -d
    .venv/bin/python scripts/graphdb_setup.py                 # waits for GraphDB, creates network-kg-sparql
    .venv/bin/python scripts/graphdb_setup.py --check         # creates nothing: exit 1 when it is missing

Running it again changes nothing. The repository's configuration is deploy/graphdb/network-kg-sparql.ttl, its id
replaced by --repository: one repository per KG_sparql process, since each load empties the repository first. The
graph subjects of containerlab2kg had theirs created by hand in the workbench (its DEPLOYMENT.md, section 7.1).
Only httpx.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
import urllib.parse
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "deploy" / "graphdb" / "network-kg-sparql.ttl"
DEFAULT_REPOSITORY = "network-kg-sparql"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default="http://localhost:7200", help="GraphDB's base URL.")
    parser.add_argument("--repository", default=DEFAULT_REPOSITORY, help="The repository's id.")
    parser.add_argument("--check", action="store_true", help="Create nothing; exit 1 when the repository is missing.")
    parser.add_argument("--wait-seconds", type=float, default=120.0,
                        help="How long to wait for GraphDB to answer (it takes about 20 s to start).")
    return parser.parse_args(argv)


def repository_ids(client: httpx.Client, url: str) -> list[str]:
    response = client.get(f"{url}/rest/repositories", headers={"Accept": "application/json"})
    response.raise_for_status()
    return [str(item.get("id")) for item in response.json()]


def wait_for(client: httpx.Client, url: str, seconds: float) -> list[str]:
    """The repositories GraphDB holds, once it answers."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return repository_ids(client, url)
        except httpx.HTTPError as exc:
            if time.monotonic() >= deadline:
                raise SystemExit(f"GraphDB at {url} does not answer after {seconds:.0f} s: {exc}") from exc
            time.sleep(2.0)


def config_for(repository: str) -> str:
    text = CONFIG.read_text(encoding="utf-8")
    return re.sub(r'rep:repositoryID "[^"]*"', f'rep:repositoryID "{repository}"', text, count=1)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    url = args.url.rstrip("/")
    with httpx.Client(timeout=30.0) as client:
        held = wait_for(client, url, args.wait_seconds)
        if args.repository not in held:
            if args.check:
                print(f"GraphDB at {url} has no repository {args.repository!r}", file=sys.stderr)
                return 1
            response = client.post(f"{url}/rest/repositories",
                                   files={"config": ("config.ttl", config_for(args.repository), "text/turtle")})
            if response.status_code >= 400:
                print(f"GraphDB refused the repository: {response.status_code} {response.text[:800]}", file=sys.stderr)
                return 1
            print(f"created repository {args.repository!r} at {url}")
        else:
            print(f"repository {args.repository!r} at {url} exists")
        size = client.get(f"{url}/repositories/{urllib.parse.quote(args.repository, safe='')}/size")
        if size.status_code >= 400:
            print(f"the repository does not answer: {size.status_code} {size.text[:400]}", file=sys.stderr)
            return 1
        print(f"it holds {size.text.strip()} statements")
    return 0


if __name__ == "__main__":
    sys.exit(main())
