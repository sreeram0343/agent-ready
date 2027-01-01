# AI release boundary

Keep Gemini disabled. Do not add credentials to the browser build, repository,
logs or issue tracker. The CLI has no durable ledger and falls back to local
analysis. A provider key alone cannot enable public AI.

For a **disposable local operator database**, set DATABASE_URL in the shell
using your local secret manager, activate the project environment and run
`python -m alembic upgrade head`. Revision 0003 initializes the switch off.
No production data migration is authorized by these instructions.

A private operator can send authenticated `POST /ai/pause` with JSON `{}`
to block new reservations without restarting. Existing requests may finish.
There is no public enable operation. Keep the database switch off until
billing, model availability, quota limits and data processing are approved.
A status flag indicating configured credentials is insufficient evidence of
available quota.

Each SDK attempt locks the control row, counts UTC daily and monthly requests
and tokens, checks active reservations, and reserves the remaining run budget
before dispatch. Settlement updates only an active row once. Missing usage
keeps the full charge. Interrupted processes can strand active reservations.
Pause and reconcile against provider records before any manual recovery.
Never clear reservations automatically. Request bodies and IP addresses are
absent from the ledger. Legacy daily counters are separate. Before transitioning
an existing database, reconcile earlier usage or wait for a new billing period.

Reservations bound admission. A provider can report higher usage after dispatch.
Enforcing a hard upstream token bound still requires verified input accounting.
The disposable stack tests concurrent PostgreSQL writers. A conservative byte envelope limits inputs and output. Missing metering keeps the full charge. Leave GEMINI_FREE_TIER_VERIFIED false until independently verified. Live Turnstile checks and independent
zero-billing verification remain release blockers. Do not enable public AI.
