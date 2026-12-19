# Deployment and recovery

## Public viewer

[Open the report viewer](https://sreeram0343.github.io/agent-ready/).
GitHub Pages serves three static files over HTTPS. The report viewer shares
the dashboard component with the operator app, but has no token prompt, API
proxy, crawler or database access. Its content security policy disallows
network connections from scripts. Browser checks exercise the two synthetic
scans and a local import. A report file is processed in memory. Avoid
opening sensitive files on shared machines or with untrusted extensions.

The repository's Pages source is GitHub Actions. A push to main or a manual
run on main publishes the exact tested artifact only after Python, dashboard,
Compose and public browser checks pass. Pull requests run checks without
publishing. Only the publish job gets Pages write and OIDC permissions.
The deployment job verifies the revision marker on the HTTPS site.

To reproduce the preflight, install the Python project, Chromium and web
dependencies as in the README. From the repository root in PowerShell run

```powershell
npm.cmd --prefix web run build:public
python scripts/check_public.py
```

To verify the live deployment after the [workflow](https://github.com/sreeram0343/agent-ready/actions/workflows/verify.yml)
finishes, use the exact deployed commit, for example

```powershell
python scripts/check_public.py --live --revision (git rev-parse HEAD)
```

If publication fails, inspect the failed job and the site's revision before
retrying. A preflight failure leaves the previous deployment in place. A
post-deployment check can fail after a release is already visible. To roll
back, revert the faulty change in a reviewed commit on main and wait for
all checks to run again. Verify that new commit with the live command.
This process never changes the operator database.

## Private operator stack

Run from the repository root with Docker Compose v2 or later. The API and web
ports bind to loopback. PostgreSQL is accessible only on the Compose network.
Keep this single-operator stack private. A separate public API deployment
would need a managed host, TLS termination, shared admission controls,
outbound network policy and an operator access policy.

## Start

Set the following environment variables from a secret manager. For a fresh
local deployment the PowerShell example generates them without printing them.
Keep the database password for subsequent starts with the same volume.
Use URL-safe alphanumeric secrets because Compose builds a connection URL.

```powershell
$env:POSTGRES_PASSWORD = [guid]::NewGuid().ToString("N")
$env:API_TOKEN = [guid]::NewGuid().ToString("N")
$env:RELEASE = git rev-parse --short HEAD
$env:APPROVED_ORIGINS = ""
docker compose config -q
docker compose up --build -d --wait
docker compose ps
```

The empty allowlist disables live scans. To opt in, set `APPROVED_ORIGINS`
to comma-separated public origins you control or have permission to scan,
including schemes. Recreate the API with `docker compose up -d --wait api`.
Open http://127.0.0.1:3000 for the demo. Use **Connect API** with the same
operator token to inspect stored reports or scan an approved origin. The
token is held in memory. Disconnect or reload to return to the offline demo.
The web container forwards operator requests to a fixed internal API address.

## Verify and monitor

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/live
Invoke-RestMethod http://127.0.0.1:8000/health/ready
$headers = @{Authorization = "Bearer $env:API_TOKEN"}
Invoke-RestMethod http://127.0.0.1:8000/scans -Headers $headers
docker compose logs --tail 50 api
```

Liveness checks the process. Readiness queries the migrated table. Check the
database container and migration logs if readiness returns 503. Request logs
show the route template, HTTP status and duration. Investigate sustained 5xx
responses. A 429 with Retry-After means a rolling one-minute budget was
exhausted. Defaults per process are six authenticated POST requests, 120
authenticated reads and 30 authentication denials. Set SCANS_PER_MINUTE
and READS_PER_MINUTE to adjust operator budgets. Invalid submissions count.
Health checks bypass those budgets. A 429 without Retry-After means another
scan is running. One API worker handles one
scan at a time with a 90-second crawl deadline. Avoid scaling workers without
a shared queue and limits. The API stores page paths and aggregate findings.
Only scan public sites without sensitive paths. Set retention policy before
long-running use. The dashboard shows at most the latest 100 snapshots.

Both the API and the dashboard proxy limit JSON submissions to 8192 bytes.
The production API disables documentation routes and rejects DEBUG=true.
The web proxy accepts HTTPS origins or the built-in local HTTP endpoints
on port 8000. It rejects redirects and returns no-store responses.

Run `python scripts/check_stack.py` with the same RELEASE after building images
to verify the stack in a fresh randomly named project. It uses generated
credentials, a new database and synthetic evidence. It rotates and restores
the API credential and checks the report survives. It removes only its own
containers and volume on exit.

## Upgrade and rollback

1. Record the working release tag and keep its local images. Back up the
   database with `docker compose exec -T db pg_dump -U agentready -Fc -f /tmp/history.dump agentready`
   and `docker compose cp db:/tmp/history.dump ./artifacts/history.dump`
   after creating the ignored artifacts directory. Protect and test backups.
2. Build a new immutable RELEASE tag and run the disposable check. Run
   `docker compose up -d --wait --no-build`. The API applies Alembic migrations
   before serving. Check readiness, history, and the dashboard.
3. For a compatible schema, restore the previous RELEASE and environment
   and run `docker compose up -d --no-build --wait`. Verify the same checks.
   Changing POSTGRES_PASSWORD does not rotate a previously initialized database.
4. For incompatible schemas, stop writes and restore the verified backup
   into a separate database before switching over. Revision 0001 creates
   the history table. Downgrading it to base drops all scan records.

Use `docker compose down` to stop the stack and retain the database volume.
Use a different Compose project and free API_PORT and WEB_PORT for parallel
deployments. Default ports are 8000 and 3000.
