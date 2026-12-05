#!/usr/bin/env python3
"""Resumable batch registration of an x402 service's endpoints across
x402 directory venues.

Each venue gets its own state file recording every endpoint it has
accepted. A run submits at most the venue's per-run cap (venues rate-limit
registrations per hour), skips anything already in state, stops that venue
cleanly on a rate-limit response, and saves state after every change — so
a run can stop, wait out a cap, and resume an hour later picking up
exactly where it left off. Idempotent: an endpoint in state is never
submitted twice.

Config: submitter.json (see submitter.json.example). Any venue token is
read from the environment only (see venues.VENUE_ENV) — never from the
config file.

Usage:
  python3 submit-batch.py [--config submitter.json] [--venue NAME]...
  python3 submit-batch.py --status        # progress per venue, no submits
"""
import argparse
import json
import os
import sys
import time

import venues as venues_mod

HERE = os.path.dirname(os.path.abspath(__file__))


def load_catalog(path, exclude_ids):
    with open(path) as f:
        cat = json.load(f)
    return [a for a in cat["assets"] if a["id"] not in exclude_ids]


def load_state(path):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {}


def save_state(path, state):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)


def pending_for(assets, state):
    return [a for a in assets if a["id"] not in state]


def run_venue(name, assets, cfg, state_dir, submit_fn=None):
    """Submit one capped batch to one venue. Returns (submitted, remaining)."""
    submit = submit_fn or venues_mod.ADAPTERS[name]
    state_file = os.path.join(state_dir, f"{name}-state.json")
    state = load_state(state_file)
    total = len(assets)
    pending = pending_for(assets, state)
    if not pending:
        print(f"[{name}] ALL DONE ({len(state)}/{total} submitted)")
        return 0, 0
    cap = int(cfg.get("venues", {}).get(name, {}).get("batch", 10))
    ok = 0
    for asset in pending[:cap]:
        res, lid, info = submit(asset, cfg)
        if res == "ratelimit":
            print(f"[{name}] RATE LIMIT on {asset['id']} — stopping this "
                  f"venue for this run: {info}")
            break
        if res:
            state[asset["id"]] = lid
            ok += 1
            print(f"[{name}] {asset['id']:24s} OK id={lid} status={info}")
            save_state(state_file, state)  # persist after every change
        else:
            print(f"[{name}] {asset['id']:24s} FAIL: {info}")
        time.sleep(1)
    remaining = total - len(state)
    print(f"[{name}] this run: {ok} submitted; total now "
          f"{len(state)}/{total}; {remaining} remain")
    return ok, remaining


def main(argv=None):
    ap = argparse.ArgumentParser(description="Resumable x402 venue submitter")
    ap.add_argument("--config", default=os.path.join(HERE, "submitter.json"))
    ap.add_argument("--venue", action="append", default=[],
                    help="venue to run (repeatable; default: all enabled)")
    ap.add_argument("--status", action="store_true",
                    help="print per-venue progress and exit")
    args = ap.parse_args(argv)

    with open(args.config) as f:
        cfg = json.load(f)
    catalog_path = cfg["catalog"]
    if not os.path.isabs(catalog_path):
        catalog_path = os.path.join(HERE, catalog_path)
    assets = load_catalog(catalog_path, set(cfg.get("exclude_ids", [])))
    state_dir = cfg.get("state_dir", os.path.join(HERE, "state"))
    if not os.path.isabs(state_dir):
        state_dir = os.path.join(HERE, state_dir)

    names = args.venue or [n for n, v in cfg.get("venues", {}).items()
                           if v.get("enabled", True)]
    unknown = [n for n in names if n not in venues_mod.ADAPTERS]
    if unknown:
        print(f"ERROR: unknown venue(s): {unknown}. "
              f"Known: {sorted(venues_mod.ADAPTERS)}", file=sys.stderr)
        return 2

    if args.status:
        for n in names:
            state = load_state(os.path.join(state_dir, f"{n}-state.json"))
            print(f"[{n}] {len(state)}/{len(assets)} submitted; "
                  f"{len(assets) - len(state)} remain")
        return 0

    total_remaining = 0
    for n in names:
        _, remaining = run_venue(n, assets, cfg, state_dir)
        total_remaining += remaining
    if total_remaining == 0:
        print("ALL DONE — every endpoint submitted to every selected venue.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
