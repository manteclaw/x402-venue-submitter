#!/usr/bin/env python3
"""Offline self-tests for x402-venue-submitter. No network: adapters are
replaced with fakes that exercise the driver's state/resume contract."""
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sb = load("submit_batch", "submit-batch.py")
venues = load("venues", "venues.py")

FAILURES = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILURES.append(name)


ASSETS = [
    {"id": "health", "name": "Health", "preview_endpoint": "/health",
     "description": "free", "price_usdc": "0"},
    {"id": "token-price", "name": "Token Price",
     "preview_endpoint": "/defi/token-price/{token}",
     "description": "price", "price_usdc": "0.01"},
    {"id": "gas-tracker", "name": "Gas Tracker",
     "preview_endpoint": "/defi/gas-tracker",
     "description": "gas", "price_usdc": "0.01"},
    {"id": "wallet-analyzer", "name": "Wallet Analyzer",
     "preview_endpoint": "/wallets/analyzer/{address}",
     "description": "wallet", "price_usdc": "0.02"},
]
CFG = {"service_base_url": "https://svc.example", "provider_name": "Prov",
       "contact_email": "you@example.com",
       "venues": {"fake": {"batch": 2}}}


def main():
    # category mapping
    check("category security", venues.category_for("/defi/token-security/x")
          == "crypto/security")
    check("category wallet", venues.category_for("/wallets/a")
          == "crypto/wallet")
    check("category default", venues.category_for("/other")
          == "crypto/defi")

    # path-param substitution: placeholder values only
    samples = {"token": "0x0000000000000000000000000000000000000002",
               "address": "0x0000000000000000000000000000000000000001"}
    url = venues.substitute_params("/defi/token-price/{token}", samples)
    check("substitution works",
          url == "/defi/token-price/0x0000000000000000000000000000000000000002")
    try:
        venues.substitute_params("/x/{missing}", samples)
        check("unsubstituted raises", False)
    except ValueError:
        check("unsubstituted raises", True)

    # index402 payload shape (built, never sent)
    p = venues.build_index402_payload(ASSETS[2], CFG)
    check("payload url", p["url"] == "https://svc.example/defi/gas-tracker")
    check("payload price is float", p["price_usd"] == 0.01)
    check("payload name prefixed", p["name"] == "Prov Gas Tracker")
    check("payload has no token field",
          not any("token" in k.lower() or "key" in k.lower() for k in p))

    # hive402 result parsing (recorded shapes, parsed offline)
    listed, verified, lid, _ = venues.parse_hive402_result(
        {"result": {"structuredContent": {"listed": True, "verified": False},
                    "content": [{"type": "text",
                                 "text": "see listing/abc123"}]}})
    check("hive parse listed", listed and not verified and lid == "abc123")
    listed2, _, lid2, _ = venues.parse_hive402_result(
        {"result": {"content": [{"type": "text",
                                 "text": "{\"listed\": false}"}]}})
    check("hive parse unlisted", not listed2 and lid2 is None)

    # driver: batch cap, state persistence, resume, rate-limit stop
    paid = [a for a in ASSETS if a["id"] != "health"]
    with tempfile.TemporaryDirectory() as td:
        calls = []

        def fake_ok(asset, cfg):
            calls.append(asset["id"])
            return True, f"id-{asset['id']}", "ok"

        ok, remaining = sb.run_venue("fake", paid, CFG, td, submit_fn=fake_ok)
        check("batch cap respected (2 of 3)", ok == 2 and remaining == 1)
        state = json.loads((Path(td) / "fake-state.json").read_text())
        check("state persisted", sorted(state) == ["gas-tracker", "token-price"])

        # resume: only the leftover is submitted; never a repeat
        ok, remaining = sb.run_venue("fake", paid, CFG, td, submit_fn=fake_ok)
        check("resume submits the rest", ok == 1 and remaining == 0)
        check("no endpoint submitted twice",
              sorted(calls) == ["gas-tracker", "token-price", "wallet-analyzer"])

        # all done: a further run submits nothing
        ok, remaining = sb.run_venue("fake", paid, CFG, td, submit_fn=fake_ok)
        check("all-done run is a no-op", ok == 0 and remaining == 0
              and len(calls) == 3)

    with tempfile.TemporaryDirectory() as td:
        def fake_rl(asset, cfg):
            return "ratelimit", None, "slow down"

        ok, remaining = sb.run_venue("fake", paid, CFG, td, submit_fn=fake_rl)
        check("rate limit stops cleanly", ok == 0 and remaining == 3)
        check("rate limit writes no state",
              not (Path(td) / "fake-state.json").exists())

        def fake_fail(asset, cfg):
            return False, None, "boom"

        ok, remaining = sb.run_venue("fake", paid, CFG, td, submit_fn=fake_fail)
        check("failures don't poison state", ok == 0 and remaining == 3
              and not (Path(td) / "fake-state.json").exists())

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S): {FAILURES}")
        return 1
    print("ALL TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
