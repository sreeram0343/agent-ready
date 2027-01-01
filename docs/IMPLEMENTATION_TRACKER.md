# Hardening tracker

Baseline 5e7755c includes 64 commits since 9b8fbf9. The pasted brief supplies the IDs.
The local founder audit differs from the named PDF. No production changes authorized.

| Finding ID | Priority | Current Status | Affected Files | Implementation | Tests | Verification |
|---|---|---|---|---|---|---|
| P0-1 | P0 | Release blocked | public.py | Signed operation scope, scan allowance and production lock | test_public.py | Isolated widget, verified hostname and action in mock tests. Live credentials pending |
| P1-1 | P1 | Partial | public_ai.tsx | Require version header and label fallback | API and browser checks for version skew, matching contract and 429 | Live rollout blocked |
| P1-2 | P1 | Partial | ledger.py client.py | Atomic reservation and pause | test_ledger.py | SQLite and [PostgreSQL race, restart and pause passed](https://github.com/sreeram0343/agent-ready/actions/runs/53163894744). Live metering unverified |
| P2-1 | P2 | Verified | requirements.lock | Hash-locked runtime | Clean Python 3.13 install | CI and pip check |
| P2-2 | P2 | Verified | pyproject.toml | Basic typing | Pyright | Zero errors |
| P2-3 | P2 | Updated | README.md SECURITY.md | Document disabled public AI and CLI fallback | Code review | Operator only |
| P2-4 | P2 | Partial | api.py public.py | Server-generated IDs, protected metrics | test_api.py test_public.py | Live AI latency unavailable |
| P2-5 | P2 | Partial | api.py public.py | Redis setting cannot override worker guard | test_core.py | Process-local limits only |
| P2-6 | P2 | Implemented | storage.py api.py | Opt-in age purge and transactional count limit | test_storage.py test_api.py | Temporary SQLite only |
| P2-7 | P2 | Partial | evidence.tsx | Withheld state | Viewer smoke | Review all failure messages |
| P2-8 | P2 | Partial | build.mjs | Static WebApplication JSON-LD and discovery files | check_public.py | Local artifact only, live scan awaits release |
| P3-1 | P3 | Implemented | evaluation | Isolated fixture origin from browser module | test_crawler.py | Fresh process |
| P3-2 | P3 | Partial | crawler.py | One sandboxed browser per rendered crawl | test_navigation.py | Hosted memory unmeasured |
| P3-3 | P3 | Implemented | fetcher.py | Limit each transport to 16 IP and TLS host pairs | test_fetcher.py | DNS rotation, reuse and cleanup |
| P3-4 | P3 | Partial | client.py | Compact input and enforce conservative ceiling | test_llm_gemini.py | Live tokens unmeasured |
| P3-5 | P3 | Verified | public.py | Availability and model only | test_public.py | Production disabled |
| P3-6 | P3 | Partial | security.py | Nonce and input screening | test_llm_gemini.py | No general injection immunity |
| P3-7 | P3 | Verified | compose.yaml | Isolated migrations and restart | check_stack.py | GitHub CI 53163894744 |
| P3-8 | P3 | Partial | verify.yml | Pins, audits and credential signatures | test_secrets.py | Tracked checkout and viewer only |
| P3-9 | P3 | Updated | .env.example | CHECK_LLMS defaults agree, lock replaces empty file | Settings review | No broader dead code claim |
| P3-10 | P3 | Partial | crawler.py | Reserve sibling HTML before dispatch | test_crawler.py | Page bodies only, no hosted RSS measurement |
| F1 | F1 | Deferred | api.py | Ownership proof pending | Existing code only | Security gate open |
| F2 | F2 | Deferred | action.yml | Composite action present | Existing code only | Security gate open |
| F3 | F3 | Deferred | api.py | Monitoring awaits ownership | Existing code only | Security gate open |
| F4 | F4 | Deferred | fixes.py | Generation exists. Review downloads | Existing code only | Security gate open |
| F5 | F5 | Deferred | public.py | Ephemeral sharing lacks deletion and path minimization | Existing code only | Security gate open |
| F6 | F6 | Deferred | protocols.py | Check integration and policy boundary | Existing code only | Security gate open |
| F7 | F7 | Deferred | api.py | Usage endpoint exists. Dashboard pending | Existing code only | Security gate open |

## Release decision

Hold public AI, production changes and feature expansion. Local checks cannot
establish hosted persistence, free project quotas, live challenge behavior
or a compatible deployed pair. See [test evidence](TEST_REPORT.md).
