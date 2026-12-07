# Locust VM setup (one time)

After this setup the Locust dashboard always has the latest tests from this repo's `master` branch. A new or
changed test appears in the dashboard a minute or two after it's merged (later when a test is running or has just
ended, see below). Nobody has to copy files or restart Locust.

## How it works

| Container | Image | What it does |
|---|---|---|
| `git-sync` | `registry.k8s.io/git-sync/git-sync:v4.4.0` | pulls `master` every 60 s with a read-only deploy key |
| `locust` | `locustio/locust:2.47.0` | runs [`supervisor.py`](supervisor.py), which starts Locust with every test under `tests/` and `--class-picker` |

On a new commit the supervisor:
1. checks once that the new tests load (`locust --list`). If they don't, it keeps the current version running and
   logs the error;
2. waits until no test is running (0 users), so a live load test is never cut off;
3. waits until 30 minutes after the last test ended (`RESTART_GRACE_SECONDS`). A test's results and the "Last run"
   bar live in Locust's memory, and a restart right after a test would wipe them before the tester downloads the
   report. The log says when it will restart;
4. restarts Locust on the new commit. The dashboard is down for a few seconds.

If Locust exits by itself, the supervisor starts it again, on the newest commit that loads.

In the dashboard, each test is one entry in **User classes**: tick the one to run.

## Setup

On the VM, in a new folder (e.g. `~/rata-loadtest-vm`):

1. **Deploy key** (read-only access to this repo only):
   ```bash
   mkdir secrets
   ssh-keygen -t ed25519 -N "" -C "locust-vm" -f secrets/deploy_key
   ssh-keyscan github.com > secrets/known_hosts
   sudo chown 65533 secrets/deploy_key && chmod 400 secrets/deploy_key   # git-sync runs as user 65533
   cat secrets/deploy_key.pub
   ```
   A repo admin adds the printed public key under **GitHub → rataid/rata-loadtest → Settings → Deploy keys →
   Add deploy key**, with **Allow write access** left off.

2. **Compose file:** copy [`docker-compose.yml`](docker-compose.yml) into the folder, next to `secrets/`.
   - Access: the dashboard has no login of its own. Anyone who can open it can start a test against any host
     and download the Test data list, so keep port `8089` reachable only from the office network or VPN (a
     firewall rule, or a reverse proxy with a password in front). Locust's old `--web-auth` / `LOCUST_WEB_AUTH`
     no longer exists (Locust 2.47 refuses to start with it), and `--web-login` needs login code that this repo
     doesn't have.
   - Port: it publishes `8089`. Stop the current Locust container first, or change the port.
   - Test data list: kept in `/home/locust/test-data.csv` on the `locust-home` volume (`RATA_TEST_DATA_FILE`), so
     it is still there after a restart. The Downloads tab's list goes next to it, `/home/locust/downloads.csv`
     (`RATA_DOWNLOADS_FILE` names another file).
   - Locust version: `locustio/locust:2.47.0` is the version the tests are checked with. Tell the team before
     changing it.

3. **Start:**
   ```bash
   docker compose up -d
   docker compose logs -f
   ```
   Expect `updated successfully` from git-sync, then `[supervisor] starting Locust on <commit>` and
   `Starting web interface`. The dashboard should list every test's user class (e.g. `StlPresignUploadUser`,
   `OrderListUser`) under **User classes**.

## Try it locally first

[`docker-compose.local.yml`](docker-compose.local.yml) runs the same setup on your machine, synced from your local
clone's committed `master` (no deploy key, nothing pushed), with the dashboard on http://127.0.0.1:8090:
```bash
docker compose -f vm/docker-compose.local.yml up -d
docker compose -f vm/docker-compose.local.yml down -v
```

## Later

| Situation | What to do |
|---|---|
| New or changed test merged to `master` | nothing |
| A merged test doesn't load | nothing on the VM: the old version keeps running; the log shows `don't load` with the error, and the team fixes the test |
| `vm/supervisor.py` changed | `docker compose restart locust` (the supervisor itself only reloads on restart). Until then the old supervisor keeps working with the new tests |
| `vm/docker-compose.yml` changed | copy it to the VM again (keep your own port and access settings), then `docker compose up -d` |
| New tests are needed right now, but a test ended less than 30 minutes ago | ask the tester whether the results are downloaded, then `docker compose restart locust` |
| Upgrade Locust | in the repo: change the `locust` image tag in both compose files, run `tools/check` (it uses that tag) and merge. On the VM: the same tag, `docker compose up -d`, then open the start form once: tick a single test and check that only its custom parameters show, and that the bar at the top appears when a test runs. Those (`common/dashboard.py`, `common/run_status.py`) depend on the dashboard's page; if a new Locust changes it, every field shows again and the bar is missing (nothing else breaks) until they're updated |
| Start a new Test data list | when everything on it has been cleaned up: `docker compose exec locust rm /home/locust/test-data.csv`, then `docker compose restart locust` |
| Stop it | `docker compose down` (`down -v` also removes the Test data list) |

What survives a restart: the **Test data** list (what the tests uploaded, for cleanup) is kept in the file above.
The results and the top bar's "Last run" (who ran what) are in memory only, which is why the supervisor waits after
a test. A running test is never cut off by a restart, so the "Load test running" bar is always right.

**Updating a VM that was set up before these changes** (the wait after a test, the Test data file): copy the new
`docker-compose.yml`, then `docker compose up -d` while no test is running. Until then everything keeps working as
before, without those two.

Don't put tokens in the compose file or the environment: values given at startup can be read in the dashboard
page source. Testers type their token into the start form for each run.
