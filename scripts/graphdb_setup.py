#!/usr/bin/env python3
"""Create the GraphDB repositories the SPARQL subjects load their graphs into, if they do not exist, and check that they answer.

    docker compose -f deploy/graphdb/compose.yml up -d
    .venv/bin/python scripts/graphdb_setup.py                 # waits for GraphDB, creates the nine repositories
    .venv/bin/python scripts/graphdb_setup.py --check         # creates nothing: exit 1 when one is missing
    .venv/bin/python scripts/graphdb_setup.py --repository network-kg-sparql-2   # only this one

The repositories are KG_sparql_full's (network-kg-sparql), KG_sparql_simple's (network-kg-sparql-simple),
KG_sparql_full_multiagent's (network-kg-sparql-multiagent), KG_sparql_simple_multiagent's
(network-kg-sparql-simple-multiagent), KG_perfect_tools' (network-kg-perfect-tools), KG_sparql_full_specialists'
(network-kg-sparql-specialists), KG_sparql_simple_specialists' (network-kg-sparql-simple-specialists),
KG_sparql_full_specialists_qwen27b's (network-kg-sparql-specialists-qwen27b) and KG_sparql_simple_specialists_qwen27b's
(network-kg-sparql-simple-specialists-qwen27b), or those given with --repository, once or more. Running it again changes nothing. Each repository's configuration is
deploy/graphdb/network-kg-sparql.ttl, its id replaced: one repository per process of a SPARQL subject, since each load
empties the repository first. The graph subjects of containerlab2kg had theirs created by hand in the workbench (its
DEPLOYMENT.md, section 7.1). Only httpx.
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
#: KG_sparql_full's, KG_sparql_simple's, their multi-agent and specialists versions' and KG_perfect_tools'
#: (`sut/KG_sparql_*/graphdb.py`, `sut/KG_perfect_tools/graphdb.py`, `DEFAULT_REPOSITORY`).
DEFAULT_REPOSITORIES = ("network-kg-sparql", "network-kg-sparql-simple", "network-kg-sparql-multiagent",
                        "network-kg-sparql-simple-multiagent", "network-kg-perfect-tools",
                        "network-kg-sparql-specialists", "network-kg-sparql-simple-specialists",
                        "network-kg-sparql-specialists-qwen27b", "network-kg-sparql-simple-specialists-qwen27b")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default="http://localhost:7200", help="GraphDB's base URL.")
    parser.add_argument("--repository", action="append", dest="repositories", default=None,
                        help="A repository's id, once or more; by default the SPARQL subjects' "
                             f"({', '.join(DEFAULT_REPOSITORIES)}).")
    parser.add_argument("--check", action="store_true", help="Create nothing; exit 1 when a repository is missing.")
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


def ensure(client: httpx.Client, url: str, repository: str, held: list[str], check: bool) -> int:
    """Create `repository` unless GraphDB holds it (or say it is missing, with `check`), then ask its size."""
    if repository not in held:
        if check:
            print(f"GraphDB at {url} has no repository {repository!r}", file=sys.stderr)
            return 1
        response = client.post(f"{url}/rest/repositories",
                               files={"config": ("config.ttl", config_for(repository), "text/turtle")})
        if response.status_code >= 400:
            print(f"GraphDB refused the repository {repository!r}: {response.status_code} {response.text[:800]}",
                  file=sys.stderr)
            return 1
        print(f"created repository {repository!r} at {url}")
    else:
        print(f"repository {repository!r} at {url} exists")
    size = client.get(f"{url}/repositories/{urllib.parse.quote(repository, safe='')}/size")
    if size.status_code >= 400:
        print(f"the repository {repository!r} does not answer: {size.status_code} {size.text[:400]}", file=sys.stderr)
        return 1
    print(f"it holds {size.text.strip()} statements")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    url = args.url.rstrip("/")
    with httpx.Client(timeout=30.0) as client:
        held = wait_for(client, url, args.wait_seconds)
        failed = [ensure(client, url, repository, held, args.check)
                  for repository in dict.fromkeys(args.repositories or DEFAULT_REPOSITORIES)]
    return 1 if any(failed) else 0


if __name__ == "__main__":
    sys.exit(main())
