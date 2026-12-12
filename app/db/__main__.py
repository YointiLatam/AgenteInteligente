"""``python -m app.db``: apply the schema to DATABASE_URL."""

from __future__ import annotations

import argparse
import sys

import psycopg

from app.db.bootstrap import ROOT, BootstrapError, bootstrap, plan_steps
from app.db.seed import seed_demo_data
from app.knowledge.settings import KnowledgeSettings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.db", description=__doc__)
    parser.add_argument("--profile", choices=("deploy", "local"), default="deploy")
    parser.add_argument("--seed", action="store_true", help="load demo data (local profile only)")
    parser.add_argument("--plan", action="store_true", help="list the SQL files and exit")
    args = parser.parse_args(argv)
    if args.seed and args.profile != "local":
        parser.error("--seed requires --profile local")

    try:
        if args.plan:
            for step in plan_steps(ROOT, args.profile):
                print(step.name)
            return 0
        configured = KnowledgeSettings().database_url
        if configured is None or not configured.get_secret_value():
            raise BootstrapError("DATABASE_URL is not set")
        url = configured.get_secret_value()
        applied = bootstrap(url, args.profile)
        for name in applied:
            print(f"applied {name}")
        print(f"schema up to date ({len(applied)} file(s) applied); checkpoint tables ready")
        if args.seed:
            seed_demo_data(url)
            print("demo data ready")
    except (BootstrapError, psycopg.Error) as error:
        print(f"schema bootstrap failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
