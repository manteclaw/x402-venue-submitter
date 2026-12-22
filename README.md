# x402-venue-submitter

Resumable batch registration of an x402 service's endpoints across the
x402 directory venues — so listing 200 endpoints on five venues is a
command you re-run hourly, not a week of form-filling.

Built during a real re-registration wave: a 209-endpoint service whose
catalog changed (a new premium tier) had to be re-submitted to every
venue it was listed on. Each venue had its own API shape, its own hourly
registration cap, and its own failure modes. The pattern that survived is
this kit.

## The contract (the durable part)

- **Per-venue state files.** `state/<venue>-state.json` maps endpoint id →
  venue listing id for everything that venue has accepted. State is saved
  after *every* successful submission, not at the end of the run.
- **Idempotent resume.** An endpoint in state is never submitted again.
  Kill the run, hit a cap, lose the network — re-running picks up exactly
  where the last run stopped.
- **Per-venue batch caps.** Each venue's config carries its hourly cap
  (PayAPI 10, 402index 10, x402dash 5 in the examples). A run submits at
  most the cap, then stops.
- **Rate-limit = stop, not retry.** A 429 / rate-limit response ends that
  venue's run cleanly with state intact. Come back in an hour.
- **Failures don't poison state.** A failed endpoint is not recorded, so
  the next run retries it — and only it and its unsubmitted peers.

Report venue progress in a fixed taxonomy so a multi-venue wave stays
legible: **confirmed-live / queued / verification-pending / rate-capped /
paywalled**. `--status` prints the numbers behind it.

## Quick start

```bash
cp submitter.json.example submitter.json   # edit: your service, catalog, caps
cp catalog.example.json catalog.json        # or point "catalog" at your registry
python3 submit-batch.py --status            # 0/199 submitted; 199 remain
python3 submit-batch.py                     # one capped batch per venue
python3 submit-batch.py --venue x402dash    # just one venue
python3 test_submitter.py                   # offline self-tests
```

The catalog is a JSON file with an `assets` array; each asset needs `id`,
`name`, `description`, `preview_endpoint`, `price_usdc`. Free endpoints
(e.g. `/health`) are excluded via `exclude_ids` in the config.

## Venue adapters

`venues.py` carries four adapters as documented examples — PayAPI and
402index (REST submit), x402dash (REST register), HIVE402 (MCP
`list_endpoint`, which probes your endpoint unpaid and lists it on a
valid x402 challenge, so `{param}` placeholders are substituted with the
`sample_values` from your config first — use placeholder values, never a
real wallet you care about).

Venue APIs drift without notice. Treat every adapter as a starting point
to verify against the venue's current docs, not a guarantee. The state /
resume / cap machinery in `submit-batch.py` is venue-agnostic: adding a
venue is one function returning `(ok, listing_id, status)` /
`("ratelimit", None, detail)` / `(False, None, detail)`.

## Secrets

No tokens live in this repo, the config, or the state files. A venue that
needs a token reads it from the environment variable named in
`venues.VENUE_ENV`. State files contain only endpoint ids and the venue's
own listing ids — they're excluded from git anyway (see `.gitignore`) so
your submission history never ships by accident.

## Limits

- Submission is not listing: several venues queue submissions for their
  own probing/review. This tool tracks *submitted*; whether a venue shows
  the endpoint publicly is the venue's timeline.
- Caps and endpoints are as observed in late 2026 and will drift.
- Stdlib-only Python 3.10+ plus `curl` on PATH.

## License

MIT — see `LICENSE`.

---
<!-- manteclaw-funnel -->
**More from Manteclaw:** free MCP server with 100 tools (no API key) — add `https://manteclaw-mcp-lite.fly.dev/mcp` to your MCP client. Paid per-call x402 APIs (signed receipts, five chains): https://manteclaw-x402.fly.dev/ · Offline dev-tool bundles: [Protocol Dev Toolkit](https://payhip.com/b/ek1vQ) and more at https://payhip.com/Manteclaw
