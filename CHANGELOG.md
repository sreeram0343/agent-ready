# Changes

## Unreleased hardening

- Verify challenge action and hostname, gate provider calls and test quota races.
- Check viewer compatibility, fallback behavior and public structured data.
- Generate request IDs on the server and check artifacts for credential signatures.
- Bound HTML batches, network pools and operator snapshot counts.
- Startup deletion now requires explicit opt-in. Review [retention](docs/OPERATIONS.md)
  and disk headroom before upgrading.
