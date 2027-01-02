# Deployment and recovery

## Public viewer

[Vercel production](https://agentready-sreeram.vercel.app/) and the
[Pages mirror](https://sreeram0343.github.io/agent-ready/) are targets for the same
static React build. Obtain release approval before following the deployment steps. The script can connect only to the configured scanner.
Files opened via **Open report** stay in memory. Avoid opening sensitive
reports on shared machines. Only submit public addresses with permission.
Do not include secrets in paths. Hosting providers may retain request metadata.

### Release procedure

1. Run the local checks below and review the GitHub Actions results.
2. For backend changes, deploy the tested commit to the existing Render Free
   Python web service `agentready-scanner` manually. Use
   `pip install --require-hashes -r requirements.lock && pip install --no-deps .`,
   Python 3.13, `ENVIRONMENT=production` and
   `PUBLIC_ORIGINS=https://agentready-sreeram.vercel.app,https://sreeram0343.github.io`.
   Set `MAX_PAGES=unlimited`, `CHECK_LLMS=false` and `RENDER_PAGES=0`.
   Keep `GEMINI_ENABLED=false`. Do not provision a Gemini key on the public
   service. Public AI and sharing are locked in production. For an approved challenge rollout,
   register the exact viewer host in Turnstile. Set only PUBLIC_TURNSTILE_SITE_KEY
   in the viewer build and TURNSTILE_SECRET_KEY in the server secret manager.
   Test the separate verification window before release. Leave both unset for
   offline development. Never configure the secret on the frontend.
   Keep auto-deploy disabled. Start one worker with this command.

   ```sh
   uvicorn agentready.public:create_public_app --factory --host 0.0.0.0 --port $PORT --workers 1 --no-access-log --no-proxy-headers --limit-concurrency 32
   ```

3. Check [liveness](https://agentready-scanner-ot4y.onrender.com/health/live)
   for HTTP 200 and status ok. Allow time for a cold start.
4. Deploy the tested GitHub revision to the Vercel Hobby project
   `agentready-sreeram` as a static site. Set root to `web`, framework to
   Other, install to `npm ci`, build to `npm run build:public`, output to
   `dist` and production `PUBLIC_SCAN_ORIGIN` to
   `https://agentready-scanner-ot4y.onrender.com`. Use the Git commit SHA
   provided by Vercel. Never publish the private Next.js app here.
5. Run the live check below. It verifies the revision, opens local sample
   reports, exercises error states and sends one real scan of the Pages
   mirror. For rollback, redeploy the previous compatible revision on each
   affected host and repeat verification. Pages requires a separate approved run.

### Capacity

The single process admits 60 attempts and six scan starts per minute,
two per target host, with two active slots. Limits reset on restart.
Requests are limited to 8 KiB and the public crawl defaults to 30 seconds (PUBLIC_CRAWL_SECONDS, 5 to 60). Longer budgets increase slot occupancy. Check upstream timeouts before changing it.
`MAX_PAGES=unlimited` removes the page count cutoff. Numeric budgets (1–100)
count attempts, excluding robots and sitemap requests. A crawl stops after a
batch reaches 32 MiB of page bodies or 4 MiB of estimated URL storage.
Sitemap traversal allows 16 XML documents. External paths and queries are
withheld. Redirect hops are not separate page attempts. Discovered equals
attempted plus skipped. Check stop_reason and warnings before interpreting a score.
Watch for HTTP 429, slow starts, provider quota notices and errors in the
stream even on HTTP 200. Suspend scanning before exceeding free allowances.
Add shared admission control and network-level egress restrictions before
scaling beyond this demo. Do not attach a payment method or enable overages.

Pushes to main run checks only. After release approval, open GitHub Actions,
select Verify AgentReady and choose Run workflow on main. This manual
run publishes the exact tested artifact only after Python, dashboard,
Compose and public browser checks pass. Pull requests run checks without
publishing. Only the publish job gets Pages write and OIDC permissions.
The deployment job verifies the revision marker on the HTTPS site.

To reproduce the preflight, install the Python project, Chromium and web
dependencies as in the README. From the repository root in PowerShell run

```powershell
npm.cmd --prefix web run build:public
python scripts/check_public.py
```

To verify Vercel, use its deployed revision, which may differ from HEAD.

```powershell
python scripts/check_public.py --live --revision 71d584f04db16976e4dff94bad7be2d18b0deea9
```

If publication fails, inspect the failed job and the site's revision before
retrying. A preflight failure leaves the previous deployment in place. A
post-deployment check can fail after a release is already visible. To roll
back, revert the faulty change in a reviewed commit on main and wait for
all checks to run again. Repeat the approved manual run and check the Pages revision.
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

## Operator snapshot retention

SCAN_STORAGE_LIMIT caps snapshot count (default 1000). A full store rejects
new snapshots with HTTP 507 or a failed job. Monitor actual disk use separately.
After approval and a verified backup, set SCAN_RETENTION_DAYS (default 90)
and SCAN_RETENTION_PURGE_ENABLED=true for startup deletion of older snapshots.
Reset the flag before the next restart for a one-time purge. This does not
delete backups, shares or usage records.
