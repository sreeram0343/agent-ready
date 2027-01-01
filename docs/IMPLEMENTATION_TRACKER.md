# Hardening tracker

Baseline 5e7755c includes 64 commits since 9b8fbf9. The pasted brief supplies the IDs.
The local founder audit differs from the named PDF. No production changes authorized.

| Finding ID | Priority | Current Status | Affected Files | Implementation | Tests | Verification |
|---|---|---|---|---|---|---|
| P0-1 | P0 | Release blocked | public.py | Signed operation scope, scan allowance and production lock | test_public.py | Isolated widget, verified hostname and action in mock tests. Live credentials pending |
| P1-1 | P1 | Partial | public_ai.tsx | Require version header and label fallback | API and browser checks for version skew, matching contract and 429 | Live rollout blocked |
| P1-2 | P1 | Partial | ledger.py client.py | Atomic reservation and pause | test_ledger.py | SQLite and [PostgreSQL race, restart and pause passed](https://github.com/sreeram0343/agent-ready/actions/runs/53163894744). Live metering unverified |
| P2-1 | P2 | Review | requirements.lock | Hash lock present. Verify clean install | Baseline | Pending |
| P2-2 | P2 | Review | pyproject.toml | Basic Pyright configured. Rerun | Baseline | Pending |
| P2-3 | P2 | Review | docs | Reconcile trust boundary | Baseline | Pending |
| P2-4 | P2 | Partial | api.py public.py | Server-generated IDs, protected metrics | test_api.py test_public.py | Live AI latency unavailable |
| P2-5 | P2 | Partial | api.py public.py | Redis setting cannot override worker guard | test_core.py | Process-local limits only |
| P2-6 | P2 | Implemented | storage.py api.py | Opt-in age purge and transactional count limit | test_storage.py test_api.py | Temporary SQLite only |
| P2-7 | P2 | Review | evidence.tsx | Withheld messages present | Baseline | Pending |
| P2-8 | P2 | Partial | build.mjs | Static WebApplication JSON-LD and discovery files | check_public.py | Local artifact only, live scan awaits release |
| P3-1 | P3 | Implemented | evaluation | Isolated fixture origin from browser module | test_crawler.py | Fresh process |
| P3-2 | P3 | Review | crawler.py | Browser reuse present | Baseline | Pending |
| P3-3 | P3 | Implemented | fetcher.py | Limit each transport to 16 IP and TLS host pairs | test_fetcher.py | DNS rotation, reuse and cleanup |
| P3-4 | P3 | Review | agent.py | Compaction present | Baseline | Pending |
| P3-5 | P3 | Review | public.py | Minimal status present | Baseline | Pending |
| P3-6 | P3 | Review | security.py | Nonce fix present | Baseline | Pending |
| P3-7 | P3 | Review | Dockerfile compose.yaml | Migration service and pinned runtime present | Baseline | Pending |
| P3-8 | P3 | Partial | verify.yml | Pins, audits and credential signatures | test_secrets.py | Tracked checkout and viewer only |
| P3-9 | P3 | Review | requirements.lock | Empty requirements removed | Baseline | Pending |
| P3-10 | P3 | Partial | crawler.py | Reserve sibling HTML before dispatch | test_crawler.py | Page bodies only, no hosted RSS measurement |
| F1 | F1 | Review | api.py | Ownership proof pending | Baseline | Pending |
| F2 | F2 | Review | action.yml | Composite action present | Baseline | Pending |
| F3 | F3 | Review | api.py | Monitoring awaits ownership | Baseline | Pending |
| F4 | F4 | Review | fixes.py | Generation exists. Review downloads | Baseline | Pending |
| F5 | F5 | Review | public.py | Ephemeral sharing lacks deletion and path minimization | Baseline | Pending |
| F6 | F6 | Review | protocols.py | Check integration and policy boundary | Baseline | Pending |
| F7 | F7 | Review | api.py | Usage endpoint exists. Dashboard pending | Baseline | Pending |
