#!/usr/bin/env python3
"""Venue adapters for x402-venue-submitter.

Each adapter takes one catalog asset and returns one of:
  (True,  listing_id, status)   submitted/registered
  ("ratelimit", None, detail)   venue cap hit — the driver stops this venue
  (False, None, detail)         this endpoint failed; the run continues

Adapters are EXAMPLES. Venue APIs drift without notice; the durable part
of this kit is the driver's state/resume contract, not any one venue's
payload shape. Verify each adapter against the venue's current docs
before a real run.

Tokens: some venues authenticate with a token. Adapters read theirs from
the environment ONLY (named per venue in VENUE_ENV below) — never from
the config file, never from code.
"""
import json
import os
import re
import subprocess

# env var each venue's token is read from (only if the venue needs one)
VENUE_ENV = {
    "payapi": None,
    "index402": None,
    "x402dash": None,
    "hive402": None,
}


def post_json(url, payload, timeout=90, headers=None):
    """POST JSON via curl (reliable through corporate/egress proxies where
    urllib's streaming can truncate long responses)."""
    cmd = ["curl", "-s", "-X", "POST", url,
           "-H", "Content-Type: application/json"]
    for h in headers or []:
        cmd += ["-H", h]
    cmd += ["-d", json.dumps(payload), "-w", "\nHTTP %{http_code}"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    body, _, code = r.stdout.rpartition("\nHTTP ")
    try:
        code = int(code.strip())
    except ValueError:
        code = 0
    try:
        data = json.loads(body) if body.strip() else {}
    except Exception:
        data = {"raw": body[:300]}
    return code, data


def category_for(path):
    """Map an endpoint path to a venue category slug."""
    for prefix, cat in [
        ("/defi/token-security", "crypto/security"),
        ("/tokens/", "crypto/token"),
        ("/wallets/", "crypto/wallet"),
        ("/defi/", "crypto/defi"),
        ("/dex/", "crypto/dex"),
        ("/chain/", "crypto/chain"),
        ("/mcp/", "crypto/status"),
        ("/ens/", "crypto/ens"),
        ("/nfts/", "crypto/nft"),
        ("/utils/", "crypto/utils"),
    ]:
        if path.startswith(prefix):
            return cat
    return "crypto/defi"


def substitute_params(preview_endpoint, samples):
    """Replace {param} placeholders in a preview endpoint with sample
    values from config. Raises ValueError if a placeholder has no sample —
    a half-substituted URL must never be submitted."""
    def repl(m):
        return samples.get(m.group(1), m.group(0))
    url = re.sub(r"\{(\w+)\}", repl, preview_endpoint)
    if "{" in url:
        raise ValueError(f"unsubstituted param in {preview_endpoint}: {url}")
    return url


# ---------------------------------------------------------------- payapi
def submit_payapi(asset, cfg):
    url = cfg["service_base_url"] + asset["preview_endpoint"]
    code, d = post_json("https://payapi.market/api/agent/submit-listing",
                        {"url": url, "email": cfg["contact_email"]})
    if d.get("ok"):
        return True, d.get("listing_id", "?"), d.get("status", "?")
    if code == 429 or "rate_limit" in json.dumps(d):
        return "ratelimit", None, json.dumps(d)[:200]
    return False, None, json.dumps(d)[:250]


# -------------------------------------------------------------- index402
def build_index402_payload(asset, cfg):
    return {
        "url": cfg["service_base_url"] + asset["preview_endpoint"],
        "name": cfg["provider_name"] + " " + asset["name"],
        "protocol": "x402",
        "http_method": "GET",
        "description": asset["description"],
        "price_usd": float(asset["price_usdc"]),
        "payment_asset": "USDC",
        "payment_network": "Base",
        "category": category_for(asset["preview_endpoint"]),
        "provider": cfg["provider_name"],
        "contact_email": cfg["contact_email"],
    }


def submit_index402(asset, cfg):
    code, d = post_json("https://402index.io/api/v1/register",
                        build_index402_payload(asset, cfg), timeout=60)
    svc = d.get("service", {}) if isinstance(d, dict) else {}
    if code == 201 and svc.get("id"):
        return True, svc.get("id"), svc.get("status", "?")
    if code == 429 or "rate" in json.dumps(d).lower():
        return "ratelimit", None, json.dumps(d)[:200]
    return False, None, f"HTTP {code} " + json.dumps(d)[:250]


# ------------------------------------------------------------- x402dash
def submit_x402dash(asset, cfg):
    url = cfg["service_base_url"] + asset["preview_endpoint"]
    code, d = post_json("https://api.x402dash.com/v1/register",
                        {"url": url}, timeout=60)
    if code == 201 and d.get("status") == "registered":
        return True, d.get("endpoint_id", "?"), \
            "verified" if d.get("verified") else "unverified"
    blob = json.dumps(d).lower()
    if code == 429 or "rate" in blob or "limit" in blob:
        return "ratelimit", None, json.dumps(d)[:200]
    return False, None, f"HTTP {code} " + json.dumps(d)[:250]


# -------------------------------------------------------------- hive402
HIVE402_MCP_URL = "https://hive402.scriptmasterlabs.com/mcp"


def _mcp_post(payload, timeout=90):
    cmd = ["curl", "-s", "-m", str(timeout), "-X", "POST", HIVE402_MCP_URL,
           "-H", "Content-Type: application/json",
           "-H", "Accept: application/json, text/event-stream",
           "-d", json.dumps(payload)]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=timeout + 30)
    body = r.stdout.strip()
    if not body:
        raise RuntimeError(f"MCP empty response (curl rc={r.returncode})")
    if body.startswith("data:"):
        lines = [ln[5:].strip() for ln in body.splitlines()
                 if ln.startswith("data:")]
        body = lines[-1] if lines else body
    return json.loads(body)


def parse_hive402_result(d):
    """Return (listed, verified, listing_id, raw_text).
    Prefers structuredContent when the server provides it."""
    sc = d.get("result", {}).get("structuredContent", {}) or {}
    text = ""
    for c in d.get("result", {}).get("content", []):
        if c.get("type") == "text":
            text += c.get("text", "")
    if not text:
        text = json.dumps(d)[:1000]
    squashed = text.replace(" ", "")
    listed = bool(sc.get("listed")) if "listed" in sc else \
        ('"listed":true' in squashed)
    verified = bool(sc.get("verified")) if "verified" in sc else \
        ('"verified":true' in squashed)
    m = re.search(r"listing/([A-Za-z0-9]+)", text)
    return listed, verified, (m.group(1) if m else None), text[:600]


def submit_hive402(asset, cfg):
    """HIVE402 lists via its MCP server: the endpoint is probed unpaid and
    listing succeeds on a valid x402 challenge, so path params must be
    substituted with real-looking sample values from config first."""
    path = substitute_params(asset["preview_endpoint"],
                             cfg.get("sample_values", {}))
    url = cfg["service_base_url"] + path
    _mcp_post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                          "clientInfo": {"name": "x402-venue-submitter",
                                         "version": "1.0"}}})
    d = _mcp_post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                   "params": {"name": "list_endpoint",
                              "arguments": {"url": url, "method": "GET",
                                            "settlement_route": "direct"}}})
    listed, verified, lid, text = parse_hive402_result(d)
    if listed:
        return True, lid, "verified" if verified else "unverified"
    if "rate" in text.lower() or "429" in text:
        return "ratelimit", None, text[:200]
    return False, None, text[:250]


ADAPTERS = {
    "payapi": submit_payapi,
    "index402": submit_index402,
    "x402dash": submit_x402dash,
    "hive402": submit_hive402,
}
