# Homelab dashboard

A lightweight dashboard for one Linux home server: system health, Docker apps, power and
internet use, Immich, bots, security, and **incidents with phone alerts** (ntfy) that tell you
what broke and why.

- **One container**, about 25 MB RAM, near-zero CPU when idle.
- **No framework, no build step:** a Python 3.13 standard-library server plus plain HTML, CSS and
  JavaScript.
- **Optional login** for the whole dashboard.
- **Read-only by design:** a read-only container that sees the host through read-only mounts.
  The only writable place is its own data volume.
- Every integration is optional: anything you don't configure just shows "not set".

Version **2.0.0**.

---

## Contents

1. [What you get](#what-you-get)
2. [Requirements](#requirements)
3. [Install (step by step)](#install-step-by-step)
4. [Configuration reference](#configuration-reference)
5. [Optional integrations](#optional-integrations)
6. [Deploy with GitHub Actions (optional)](#deploy-with-github-actions-optional)
7. [Update, back up, uninstall](#update-back-up-uninstall)
8. [Incidents and phone alerts](#incidents-and-phone-alerts)
9. [Links are found automatically](#links-are-found-automatically)
10. [Try it with fake data](#try-it-with-fake-data)
11. [Troubleshooting](#troubleshooting)
12. [How it works and security](#how-it-works-and-security)

---

## What you get

| Section | Pages |
|---|---|
| **Home** | Whether everything runs, each problem with a button to its incident, small jobs for later, gauges, and quick links to your apps. |
| **Apps** | **All apps** (every app that publishes a port, found automatically), **Containers**, **Immich**, **Bots** (bots, GitHub runner, last deploy) and **Minecraft**. |
| **Server** | **Overview** (health check, system services, the machine), **Performance** (1 hour, 24 hours or 7 days, each core, swap, busiest programs), **Storage** (free space and when it would be full, Docker, photos), **Network** (live speed, delay, outages, data per day), **Power** (use, cost, battery, power cuts) and **Updates**. |
| **Incidents** | What broke, when and why: the error line from the logs, the exit code explained, a timeline and the logs. Ignore and mute controls, with an optional PIN. |
| **Access** | **Devices**: every device on your Wi-Fi, with Allow and Block ([needs a helper](#only-allow-your-own-devices-optional)). **Security**: failed SSH logins, firewall, tunnel, and the dashboard's own login. |

Data per day, and electricity use, need the [energy tracker](#energy-tracker). It works on a PC and a
phone, in light and dark. Pages refresh themselves every 10 to 30 seconds. Old addresses such as
`#health` and `#links` still work.

---

## Requirements

**Required**

| Tool | Version | Why | Check with |
|---|---|---|---|
| Linux server | any modern distro; tested on Ubuntu 24.04 to 26.04 | reads `/proc`, `/sys`, apt and ufw files | `uname -a` |
| Docker Engine | 24 or newer | runs the dashboard and is what it watches | `docker --version` |
| Docker Compose plugin | **v2.24.4 or newer** | `docker compose` (the mock file uses `!reset` and `!override`) | `docker compose version` |
| git | any | to download and update | `git --version` |
| A web browser | any current one | to open the dashboard | — |

The server needs internet access to build the image the first time (it pulls
`python:3.13-alpine`). Your browser loads icons from `cdn.jsdelivr.net`.

**Optional**

| Tool | Gives you |
|---|---|
| [ntfy](https://ntfy.sh) server, self-hosted, and the ntfy phone app | phone alerts for incidents |
| [Immich](https://immich.app) | the Immich page |
| A GitHub organisation with a self-hosted Actions runner on the server | runner status, last deploy, and automatic deploys on push |
| An energy tracker that writes `energy_tracker.db` and `live.json` ([format](#energy-tracker)) | the Power page and data per day on the Network page |
| ufw, playit.gg, MC Panel | their rows on the Server, Apps and Access pages |
| Python 3.13 | only to run the tests or the server without Docker |

| `iptables`, `iproute2`, `bash`, `python3` and systemd on the server | [blocking other devices](#only-allow-your-own-devices-optional) and the device list |

Nothing else is installed on the host. No Node.js, no database server.

---

## Install (step by step)

All commands run **on the server**, as a user that may use Docker (a member of the
`docker` group, or with `sudo`).

**1. Install Docker and the Compose plugin** (skip if `docker compose version` already
prints v2.24.4 or newer). Follow the official guide for your distro:
<https://docs.docker.com/engine/install/>. On Ubuntu that is the "Install using the apt
repository" section. Then let your user run Docker without sudo, and log out and back in:

```bash
sudo usermod -aG docker $USER
```

**2. Download the dashboard**

```bash
git clone https://github.com/<owner>/<repo>.git homelab-dashboard
```

```bash
cd homelab-dashboard
```

**3. Create your settings file**

```bash
cp .env.example .env
```

```bash
chmod 600 .env
```

Open `.env` in an editor (`nano .env`) and set at least these:

- `DASHBOARD_NAME`
- `TZ`
- `DASHBOARD_PUBLIC_URL`, which is `http://<server-ip>:3000`. Find the IP with
  `hostname -I`.

Leave everything else empty for now. [Configuration reference](#configuration-reference)
explains each line.

**4. Start it**

```bash
docker compose up -d --build
```

**5. Check it is healthy.** After about 20 seconds this should print `"ok": true`:

```bash
docker exec homelab-dashboard wget -qO- http://127.0.0.1:3000/healthz
```

**6. Open it** at `http://<server-ip>:3000` from any device on your network. If it doesn't
load from another device, allow the port in the firewall:

```bash
sudo ufw allow 3000/tcp
```

**7. Add the optional parts** you want: [phone alerts](#phone-alerts-ntfy),
[Immich](#immich), [GitHub](#github-runner-and-deploys), [energy tracker](#energy-tracker), a
[password](#password-optional) and an [admin PIN](#admin-pin-optional). After any change to `.env`, run `docker compose up -d` again.

> **Keep it on your home network.** Set a [password](#password-optional) if other people use your
> Wi-Fi. The login travels over plain HTTP, so don't forward
> port 3000 on your router. For access from outside, use a VPN such as Tailscale or
> WireGuard.

---

## Configuration reference

Everything lives in `.env` next to `docker-compose.yml`. Empty means off. Keep comments on
their own lines: text after a value becomes part of the value.

| Variable | Default | What it does |
|---|---|---|
| `DASHBOARD_NAME` | `homelab` | Name in the header and the browser tab. |
| `DASHBOARD_PORT` | `3000` | Port on the host. |
| `TZ` | `UTC` | Time zone for times and "today", e.g. `Asia/Kolkata`. |
| `DASHBOARD_PUBLIC_URL` | — | Address your phone uses to reach the dashboard. Tapping an alert opens `<this>/#incidents/<id>`. |
| `DASHBOARD_PASSWORD` | — | **Secret, optional.** If set, nothing is shown without signing in. Also needed for Allow and Block on the Access page. |
| `INTERNET_CHECK_HOST` | `1.1.1.1` | Every 5 minutes the server opens a connection to this host on port 443, to measure delay and outages. `off` stops it. |
| `DASHBOARD_ADMIN_PIN` | — | **Secret, optional.** If set, the Ignore/Mute buttons ask for this PIN. Empty means anyone who can open the dashboard can use them. |
| `IGNORE_STOPPED_CONTAINERS` | — | Comma-separated container names that are stopped on purpose, so they never alert. |
| `NTFY_URL` | — | Your ntfy server, as the container reaches it, e.g. `http://192.168.1.10:8085`. |
| `NTFY_TOKEN` | — | **Secret.** ntfy access token (`tk_…`) that may publish to the topic. |
| `NTFY_TOPIC` | `server-alerts` | ntfy topic for alerts. |
| `IMMICH_URL` | — | Immich address, e.g. `http://192.168.1.10:2283`. |
| `IMMICH_API_KEY` | — | **Secret.** Immich API key. |
| `DASH_GITHUB_ORG` | — | GitHub organisation that owns your self-hosted runner. |
| `DASH_GITHUB_RUNNER` | first runner | Runner name to show. |
| `DASH_GITHUB_TOKEN` | — | **Secret.** Fine-grained, read-only GitHub token. |
| `ENERGY_DIR` | `/opt/energy-tracker` | Host folder with `energy_tracker.db` and `live.json`. |
| `RATE_INR_PER_KWH` | `5` | Electricity price per kWh, used for the cost. |
| `CPU_HOT_MINUTES` | `10` | How long the processor must stay at 80 °C or more before it alerts. Shorter spikes only show on Home. |
| `HEAT_QUIET_WINDOW` | — | Daily time range when heat is expected, like `02:55-03:15` for a nightly job. Heat inside it never alerts. |
| `RUNNER_DIR` | — | Host folder of your GitHub runner, e.g. `/home/you/actions-runner`. Optional extra check for runner alerts. |

Never commit `.env`; it is already in `.gitignore`.

---

## Optional integrations

### Phone alerts (ntfy)

1. Run an ntfy server; see the [self-hosting docs](https://docs.ntfy.sh/install/). Turn on
   access control (`auth-default-access: deny-all`) so only your users can read and
   publish.
2. Create a user for the phone, a user for the dashboard, and the dashboard's token:

   ```bash
   ntfy user add phone
   ```

   ```bash
   ntfy user add dashboard
   ```

   ```bash
   ntfy access phone server-alerts read-only
   ```

   ```bash
   ntfy access dashboard server-alerts write-only
   ```

   ```bash
   ntfy token add dashboard
   ```

3. Put the server address in `NTFY_URL` and the `tk_…` token in `NTFY_TOKEN`, then run
   `docker compose up -d`.
4. On your phone, install the ntfy app. Add your server under Settings → Users (user
   `phone`), then subscribe to the `server-alerts` topic on your server.
5. Make urgent alerts ring: in the app, open the topic's settings and allow
   priority 5 and 4 notifications to make sound and break through Do Not Disturb if you want.
6. Test it: start a container that keeps crashing. Within about a minute you should get an
   alert and see an incident.

   ```bash
   docker run -d --name crashtest --restart always alpine sh -c "echo boom; exit 1"
   ```

   Clean up afterwards; the incident resolves a minute later:

   ```bash
   docker rm -f crashtest
   ```

### Password (optional)

Set `DASHBOARD_PASSWORD` in `.env` to a long password made of letters, numbers and dashes (`$`, `#` and quotes
have a special meaning in `.env` files), then run `docker compose up -d`. The whole
dashboard then asks for it once per browser and remembers it for 30 days. Five wrong tries lock that
address out for 15 minutes and send a phone alert. **Access → Security** has a button that signs out
every device; changing the password does the same. `/healthz` stays open, because Docker checks it.

### Admin PIN (optional)

Without a PIN, anyone who can open the dashboard can use the Ignore and Mute buttons. That is
fine on a home network you trust. If other people share your network, set
`DASHBOARD_ADMIN_PIN` in `.env` to a PIN of at least 6 digits, then run
`docker compose up -d`. The **Ignore…** menu then asks for the PIN once per browser and
remembers it for 30 days. See [Ignore and mute](#ignore-and-mute).

### Only allow your own devices (optional)

By default anyone on your Wi-Fi can open the server's apps. `tools/homelab-access.sh` makes the
server ignore every device on the home network that is not on your list. It covers Docker ports,
IPv4 and IPv6. It runs on the host, not in the dashboard container, and needs `bash`, `iptables`,
`iproute2` and systemd (all standard on Ubuntu).

There are two parts. `homelab-access` does the blocking. `homelab-access-sync` connects it to the
dashboard's **Access** page, so you see every device and use buttons. It also needs `python3`
(standard on Ubuntu).

1. Set a [password](#password-optional) first. Without one, any device could allow itself, so the
   buttons stay off.
2. Install both on the server, from this folder:

   ```bash
   sudo install -m 755 tools/homelab-access.sh /usr/local/sbin/homelab-access
   ```

   ```bash
   sudo install -m 755 tools/homelab-access-sync.py /usr/local/sbin/homelab-access-sync
   ```

   ```bash
   sudo homelab-access-sync install
   ```

3. On each phone, give your home Wi-Fi a fixed address: Android **Use device MAC**, iPhone
   **Private Wi-Fi Address: Fixed** or **Off**. Then reconnect it.
4. Open **Access** in the dashboard and press **Allow** on each of your own devices, including the
   one you are using. Nothing is blocked yet.
5. Try it. It undoes itself after 5 minutes:

   ```bash
   sudo homelab-access try
   ```

6. Keep it, also after a restart:

   ```bash
   sudo homelab-access on
   ```

Turn it off with `sudo homelab-access off`. Turning it on or off is only possible on the server, not
from the dashboard. Without the dashboard, use `sudo homelab-access devices`, `add MAC NAME`,
`remove MAC` and `status`. To disconnect the Access page, run `sudo homelab-access-sync uninstall`.

- **How the page works:** every 2 minutes the server sends one tiny packet to each address on your
  home network to see who answers. Allow and Block are written to the dashboard's own data folder;
  the helper checks each one (a valid device address and a plain name) and carries it out. Requests
  older than 10 minutes are dropped. Each change sends a phone alert if ntfy is set up.
- **After you update this repository,** run the two `install -m 755` commands again.
- **Still open to everyone:** SSH on port 22 (your way back in, so use a strong password or keys),
  ping, and Tailscale's encrypted port. Tailscale connections are not filtered.
- **Also blocked:** new connections from the internet through your router, such as port forwards.
  Tunnels that connect outwards (playit, Cloudflare Tunnel) keep working.
- **Not a replacement for passwords:** a device address can be copied. Wi-Fi extenders that hide
  device addresses can also let visitors in or lock you out.

### Immich

1. In Immich, sign in as an **admin**. Go to Account settings → API keys → New API key.
2. Give it read-only permissions:
   - `server.statistics`
   - `server.storage`
   - `job.read` (called `queue.read` on newer versions)
3. Set `IMMICH_URL` and `IMMICH_API_KEY`, then run `docker compose up -d`.

### GitHub runner and deploys

1. Create a fine-grained personal access token at GitHub → Settings → Developer settings →
   Fine-grained tokens. Set **Resource owner** to your organisation, and give it:
   - Organization permissions: **Self-hosted runners: Read-only**.
   - Repository access: **All repositories**, with **Actions: Read-only** and
     **Metadata: Read-only**.
2. Set `DASH_GITHUB_ORG`, `DASH_GITHUB_RUNNER` (optional) and `DASH_GITHUB_TOKEN`, then run
   `docker compose up -d`.

### Energy tracker

The Power and Network pages read files from `ENERGY_DIR`. Any script can produce them:

- **`energy_tracker.db`** (SQLite), table `daily_reports`, one row per finished day:
  - `date` (`YYYY-MM-DD`)
  - `cpu_kwh`, `total_kwh`, `cost_inr`
  - `rx_bytes`, `tx_bytes` (internet traffic)
  - `hours`
- **`live.json`**, today's running totals, rewritten every 30 seconds or so:

```json
{"date": "2026-11-24", "cpu_kwh_so_far": 0.031, "total_kwh_so_far": 0.13, "cost_so_far": 0.65,
 "rx_bytes": 104857600, "tx_bytes": 20971520, "hours": 11.2,
 "updated_at": "2026-11-24T11:12:00+05:30"}
```

Write `live.json` atomically: write a temp file in the same folder, then `os.replace()` it.
The dashboard calls the tracker "running" when a process whose command line contains
`energy_report` exists and `live.json` is under 3 minutes old. Without these files the tabs
say "not set" and everything else still works.

### Docker labels

Optional labels on your own containers:

```yaml
labels:
  homelab.ignore: "true"        # never alert or open incidents for this container
  homelab.name: "Bunkers"       # link name on All apps
  homelab.description: "Bunker planner"
  homelab.icon: "shield-home"   # any Material Design Icons name
  homelab.color: "#38bdf8"
  homelab.group: "Projects"     # Apps, Minecraft, Monitoring, Projects, or your own
  homelab.port: "3001"          # which host port, if it publishes several
  homelab.path: "/admin"
  homelab.scheme: "https"
  homelab.hide: "true"          # leave it off All apps
```

Minecraft worlds made by MC Panel carry `mcpanel=1`. They show as worlds and are allowed to be
stopped.

---

## Deploy with GitHub Actions (optional)

Instead of running `docker compose up -d --build` by hand, you can deploy on every push to
`main`. `.github/workflows/deploy.yml` is included. It runs on a **self-hosted runner on the
server itself** and does these steps:

1. Runs the tests in mock mode; a failing test stops the deploy.
2. Writes `.env` from your repository secrets and variables (never printed).
3. Runs `docker compose up -d --build --remove-orphans`.
4. Waits for `/healthz`.
5. Deletes `.env`.

Set it up:

1. **Add a self-hosted runner** on the server under the user that runs Docker: repository
   (or organisation) → Settings → Actions → Runners → New self-hosted runner. Follow the
   commands GitHub shows, then install it as a service with `sudo ./svc.sh install` and
   `sudo ./svc.sh start`.
2. **Add secrets** under Settings → Secrets and variables → Actions → **Secrets**. Add only the
   ones you use:
   - `DASHBOARD_PASSWORD`
   - `DASHBOARD_ADMIN_PIN`
   - `NTFY_TOKEN`
   - `IMMICH_API_KEY`
   - `DASH_GITHUB_TOKEN`
3. **Add variables** on the **Variables** tab of the same page. Use the same names as in
   [Configuration reference](#configuration-reference):
   - `DASHBOARD_NAME`, `DASHBOARD_PORT`, `TZ`, `DASHBOARD_PUBLIC_URL`
   - `IGNORE_STOPPED_CONTAINERS`
   - `NTFY_URL`, `NTFY_TOPIC`
   - `IMMICH_URL`
   - `DASH_GITHUB_ORG`, `DASH_GITHUB_RUNNER`
   - `ENERGY_DIR`, `RATE_INR_PER_KWH`
   - `CPU_HOT_MINUTES`, `HEAT_QUIET_WINDOW`, `RUNNER_DIR`, `INTERNET_CHECK_HOST` (all optional)
4. Push to `main`, or run the workflow by hand from the Actions tab.

> **Public repository?** GitHub warns against self-hosted runners on public repositories,
> because a pull request from a fork could run code on your server. Either keep the deploy
> repository private, or set Settings → Actions → General → "Fork pull request workflows" to
> require approval for all outside contributors. The workflow itself only runs on `push` to
> `main` and by hand.

---

## Update, back up, uninstall

**Update**

```bash
git pull
```

```bash
docker compose up -d --build
```

**From version 1:** nothing to change; your incidents and rules stay. The 7-day charts, delay and growth
forecast start empty and fill up over the next days.

**Back up incidents, ignore rules and history.** They live in the Docker volume
`homelab-dashboard_dashboard-data`:

```bash
docker run --rm -v homelab-dashboard_dashboard-data:/data -v "$PWD":/backup alpine tar czf /backup/dashboard-data.tgz -C /data .
```

**Uninstall.** Removes the container. Add `-v` to delete the incidents volume too.

```bash
docker compose down
```

---

## Incidents and phone alerts

The check behind Home's problem list runs every 30 seconds. A problem becomes an
**incident** after it lasts 60 seconds; crash loops and out-of-memory kills count at once. The
dashboard saves the evidence right then and sends a phone alert. When the problem has been gone
for 60 seconds, the incident is resolved and you get "✅ resolved after X min".

| Priority | Problems | Phone |
|---|---|---|
| **Urgent** | an app is down, crash-looping (3+ restarts in 15 min), or killed for running out of memory | priority 5, rings |
| **High** | app unhealthy, CPU ≥ 80 °C for 10 min, SSD ≥ 65 °C, RAM ≥ 90 %, disk ≥ 85 %, running on battery, playit down, energy tracker stopped, runner offline, deploy failed, 20+ failed SSH logins | priority 4 |
| **Home only** | updates waiting, restart needed, firewall off, a few failed SSH logins, energy tracker stuck | never: amber on Home only, no incident |

- **Guards against false alarms:**
  - **Heat** alerts only when it lasts (`CPU_HOT_MINUTES`, 10 by default). A short spike, like a
    nightly job, shows on Home only and names the busiest process (e.g. "likely Immich's
    background jobs"). Set `HEAT_QUIET_WINDOW` for planned busy times.
  - **The GitHub runner** only alerts as offline when the host agrees. If GitHub says "offline"
    but the runner's process is running on this server (or its log under `RUNNER_DIR` shows
    activity), the card notes "GitHub reports offline, runner service is running" and nothing
    alerts, unless GitHub keeps saying offline for over an hour.
- **CPU per program** is shown as a share of the whole processor, e.g. "immich 65% of CPU
  (2.6 of 4 cores)", never as per-core numbers above 100 %.
- One alert per problem, then a reminder every 3 hours while it lasts. Tapping an alert opens
  the incident.
- **Not alerted:**
  - containers you stopped yourself (`docker stop`, `docker kill`, `docker compose stop`)
  - stopped MC Panel worlds
  - names in `IGNORE_STOPPED_CONTAINERS`
  - one-off containers: Docker's random names like `nice_mcnulty`, no compose project, and
    stopped after under 2 minutes

  The Containers page shows these in grey.
- **Evidence for apps:**
  - the exit code and what it means
  - out-of-memory kill
  - restarts
  - the health check
  - Docker events
  - the last 150 log lines

  The headline is the line that explains the failure, e.g. the final exception of a Python
  traceback. Info lines like `✅ Sentry Error Tracking: ENABLED` never count. If nothing real is
  found, the card says "No error found in the logs; it exited with code N".
- **Evidence for server problems:** the last hour of the value, and the busiest programs and
  apps at that moment.
- **Secrets are hidden** before anything is stored or shown: Discord tokens and webhooks, ntfy
  and GitHub tokens, `Bearer …`, `password=…`, API keys and passwords in URLs.
- Incidents are stored in SQLite on the data volume, so they survive restarts and updates. Logs
  are capped at 200 KB per incident, and resolved incidents are deleted after 30 days. If the
  database file is ever damaged, it is moved aside as `incidents.db.corrupt-<time>` and a fresh
  one is started.

### Ignore and mute

Every incident has an **Ignore…** menu. If you set an [admin PIN](#admin-pin-optional), it asks
for it first.

- **Ignore this container:** no more incidents or alerts for it. It still shows its real state,
  in grey with an "ignored" tag.
- **Ignore this error everywhere:** matches the error line. Numbers, ids and timestamps don't
  matter.
- **Mute for 1 h / 8 h / 24 h / 7 days:** the same, but temporary.

**Manage ignored**, under the filters, lists every rule with an **Un-ignore** button. Ignored
problems never alert, not even "resolved". The `homelab.ignore: "true"` label does the same as
config.

With a PIN, it is remembered per browser for 30 days in a signed, HttpOnly cookie. Five wrong
tries lock it for 15 minutes, and changing the PIN signs every browser out.

---

## Links are found automatically

Every container that **publishes a host port** gets a link. The browser builds it from the
address you opened the dashboard with plus that port, so the same links work on the LAN and
over a VPN, and no IP is stored anywhere.

- **Hidden:**
  - the dashboard itself
  - containers without published ports
  - ports bound to `127.0.0.1`
  - databases and caches (postgres, redis, valkey, mysql, mariadb, mongo)
- **Known apps** get a proper name and icon: Immich, Beszel, MC Panel, Jellyfin, AdGuard Home,
  Vaultwarden, Dozzle, Dockge, Uptime Kuma, Navidrome, Gitea, Forgejo, code-server, n8n,
  PocketBase, Umami, Excalidraw and IT-Tools. Anything else goes under **Projects**. Use
  [labels](#docker-labels) to change any of it.
- **NEW** marks apps first seen in the last 24 hours.

---

## Try it with fake data

Mock mode shows realistic fake data, including example incidents, and reads nothing from the
host. It works on Windows and macOS with Docker Desktop:

```bash
docker compose -f docker-compose.yml -f docker-compose.mock.yml up -d --build
```

Open <http://localhost:3000>. Stop it with:

```bash
docker compose -f docker-compose.yml -f docker-compose.mock.yml down
```

Or without Docker, with Python 3.13. On Windows PowerShell, use `$env:MOCK=1` instead:

```bash
cd server-api && MOCK=1 DATA_DIR=./.data python app.py
```

**Tests** (mock mode, standard library only):

```bash
cd server-api && MOCK=1 DATA_DIR=/tmp/dash-test python -m unittest -v test_dashboard
```

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `docker compose` says `unknown tag !reset` | Compose is older than v2.24.4. Update the Docker Compose plugin. |
| Page doesn't load from another device | Check `docker compose ps`. Allow the port with `sudo ufw allow 3000/tcp`. Use the server's LAN IP, not `localhost`. |
| A card says "not set" | That integration's variables are empty in `.env`. Fill them in and run `docker compose up -d`. |
| The Containers page says "Docker isn't reachable" | `/var/run/docker.sock` isn't mounted, or rootless Docker uses another socket path. Mount yours at `/var/run/docker.sock`. |
| No phone alerts | Check `docker compose logs dashboard`. `ntfy: send failed (HTTP 403)` means the token can't publish to the topic; `URLError` means `NTFY_URL` isn't reachable from the container. The token is never logged. |
| Temperatures or battery show "Unknown" | The machine doesn't expose those sensors in `/sys`. That's normal on VMs. |
| Failed SSH logins show "Unknown" | The host has no `/var/log/auth.log`, which happens on journald-only systems. |
| Container is marked unhealthy or restarted itself | `/healthz` returns 503 when the incident monitor stops ticking, and after 5 minutes the process exits so Docker's restart policy starts it fresh. `docker compose logs dashboard` shows why (`watchdog: …` or `incident monitor failed: …`). |
| Access page says "Not set up yet" or "The helper stopped answering" | On the server: `systemctl status homelab-access-sync.timer` and `journalctl -u homelab-access-sync`. |
| Forgot the password | Change `DASHBOARD_PASSWORD` (in `.env`, or in the repository secrets) and start or deploy again. |
| Everything else | `docker compose logs --tail 100 dashboard` |

---

## How it works and security

```
browser ──► :3000  homelab-dashboard container (Python, stdlib only)
                    ├─ serves the page (web/) and one HTML panel per page (/panel/<page>)
                    ├─ reads, read-only:  /proc, /sys, the host's / at /hostfs, the Docker socket,
                    │                     the Immich API, the GitHub API
                    ├─ writes only to /data (named volume): incidents.db, access-requests.json
                    └─ sends phone alerts to your ntfy (optional)
```

- The container has a read-only filesystem, drops every Linux capability except
  `DAC_READ_SEARCH` (needed to read `auth.log`), and sets `no-new-privileges`. Memory is capped
  at 64 MB and Docker's log file at 3 MB.
- The Docker socket is mounted read-only, and the dashboard only ever sends `GET` requests.
  Note that any process with the Docker socket is powerful, so keep the dashboard on a trusted
  network.
- The write actions (ignore and mute rules, allow and block requests) need a custom request header and a JSON body,
  so other websites can't trigger them. If a PIN is set, they also need it, and PIN tries are
  rate-limited.
- Pages are sent with `Content-Security-Policy`, `X-Frame-Options: DENY` and `nosniff`.
- Each data source is cached for 15 to 60 seconds. A source that fails shows "Unknown" or
  "not set" and never breaks the page.
- `GET /healthz` reports the version, whether the incident monitor is alive and its last error. A
  watchdog restarts the process if the monitor hangs for 5 minutes. Read-only JSON
  is also available at:
  - `/health/system`, `/health/battery`, `/health/ssd`, `/health/updates`
  - `/energy`, `/traffic`
  - `/docker`, `/immich`, `/github`, `/security`, `/tracker`
  - `/links`, `/problems`, `/incidents`, `/performance`, `/machine`

  With a password set, only `/healthz` answers without signing in.

### Repository layout

```
docker-compose.yml          # the dashboard container; settings come from .env
docker-compose.mock.yml     # override for trying it with fake data
.env.example                # every setting, documented
server-api/
  Dockerfile
  app.py                    # data collection, caching, incident monitor, HTTP server
  panels.py                 # renders each page (HTML + inline SVG charts)
  links.py                  # finds app links from Docker; known-app catalog
  access.py                 # Access page: reads the device list, writes Allow/Block requests
  incidents.py              # incidents and history (SQLite), evidence, secret redaction, ntfy
  test_dashboard.py         # smoke tests (mock mode)
  web/                      # index.html, app.css, app.js, login.html, login.js, theme.js, favicon.svg
tools/
  homelab-access.sh         # blocks devices that aren't on your list (runs on the host)
  homelab-access-sync.py    # connects it to the Access page (runs on the host)
design/ui-prototype.html    # the clickable design prototype, with made-up data
.github/workflows/deploy.yml
```

## License

[MIT](LICENSE): free to use, change and share, with no warranty.
