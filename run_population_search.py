"""Run full population scenarios serially, releasing each process's caches."""

import argparse
import subprocess
import sys

from population_run import DEFAULT_AMOUNTS, load_run, new_run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--reuse-existing-baseline", action="store_true")
    parser.add_argument("--amounts", type=float, nargs="+", default=DEFAULT_AMOUNTS)
    args = parser.parse_args()
    run = load_run()[0] if args.reuse_existing_baseline else new_run()
    worker = [
        sys.executable,
        "-u",
        "population_search.py",
        "--year",
        str(args.year),
        "--run",
        str(run),
    ]
    if not args.reuse_existing_baseline:
        subprocess.run(
            worker + ["--baseline-only", "--amounts", *map(str, args.amounts)],
            check=True,
        )
    for amount in args.amounts:
        subprocess.run(
            worker + ["--reuse-baseline", "--amounts", str(amount)], check=True
        )


if __name__ == "__main__":
    main()
