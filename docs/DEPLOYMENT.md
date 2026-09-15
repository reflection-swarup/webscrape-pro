# Deploying WebScrape Pro to Oracle Cloud (Always Free)

A single always-on host running the full stack, reachable over HTTPS on your own
domain, with no inbound port open on the server.

Why this shape:

- **Oracle Always Free** is the only free tier left that runs this stack
  unchanged. It gives a persistent VM rather than a request-scoped container, so
  the Celery worker, Redis and Postgres all just run. Render excludes background
  workers from its free tier and expires free Postgres after 30 days; Fly.io and
  Koyeb no longer offer a free tier to new users.
- **Cloudflare Tunnel** dials outward from the VM, so nothing needs to be open
  inbound. That gives free HTTPS, keeps the server's IP out of DNS, and avoids
  Oracle's two independent firewalls disagreeing with each other.

Expect about 45 minutes, most of it waiting for the image to build.

---

## Before you start

- A credit card for Oracle signup. Always Free resources are not charged, but
  the card is required to verify the account.
- A domain you control, with its nameservers pointed at Cloudflare (free plan).
- Your project pushed to GitHub.

A note on speed: this will **not** make scrapes noticeably faster. Roughly 98%
of a scrape is network wait and the politeness delay, and the Ampere cores are
slower per-thread than a modern laptop. Deploy for availability — an always-on
demo link — not for throughput.

---

## 1. Create the VM

In the Oracle Cloud console: **Compute → Instances → Create instance**.

| Setting | Value |
|---|---|
| Image | Ubuntu 24.04 (**aarch64** build) |
| Shape | `VM.Standard.A1.Flex` — Ampere, **Always Free eligible** |
| OCPUs / memory | 2 OCPU / 12 GB |
| Boot volume | 50 GB is plenty; the image is ~4 GB |
| SSH key | Upload your public key |

Two things that catch people out:

- **Capacity.** Ampere A1 is in heavy demand and often returns *"Out of host
  capacity"*. Frankfurt and Singapore usually provision in minutes; US East
  frequently does not. Your home region is fixed at signup, so choose it with
  this in mind. If you see the error, retry periodically — it does clear.
- **The free allowance was halved to 2 OCPU / 12 GB in June 2026** (it was 4/24).
  12 GB is still around four times what this stack needs.

You do **not** need to open any ports in the security list. The tunnel is
outbound-only. Leave the default rules alone.

---

## 2. Install Docker

SSH in as `ubuntu@<instance-ip>`, then:

```bash
sudo apt-get update && sudo apt-get upgrade -y
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
newgrp docker          # or log out and back in
docker --version && docker compose version
```

Oracle's Ubuntu images ship iptables rules that reject most inbound traffic. That
is fine here and worth leaving alone — nothing needs to reach this host directly.

---

## 3. Create the Cloudflare Tunnel

In the Cloudflare dashboard: **Zero Trust → Networks → Tunnels → Create a
tunnel**, choose **Cloudflared**, and name it `webscrape-pro`.

Copy the token it shows — a long string starting `eyJ...`. That is the only
credential the server needs.

Then add a **public hostname** to the tunnel:

| Field | Value |
|---|---|
| Subdomain | `scrape` (or whatever you like) |
| Domain | your domain |
| Service type | **HTTP** |
| URL | `frontend:80` |

`frontend:80` is a name on the compose network, not a public address. The
frontend container serves the UI and reverse-proxies `/api` and `/health` to the
API, so this one route covers everything.

---

## 4. Configure and launch

```bash
git clone https://github.com/reflection-swarup/webscrape-pro.git
cd webscrape-pro
cp .env.example .env
```

Generate real secrets — do not reuse anything from your laptop:

```bash
# One API key per person who will use the service.
python3 -c "import secrets; print('me:' + secrets.token_urlsafe(32))"
python3 -c "import secrets; print('demo:' + secrets.token_urlsafe(32))"

# Postgres password and SECRET_KEY.
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

Edit `.env`:

```ini
ENVIRONMENT=production
SECRET_KEY=<generated>
POSTGRES_PASSWORD=<generated>

# Each label is a row owner: a key only ever sees its own jobs.
API_KEYS=me:<key1>,demo:<key2>

# Your public hostname, for the browser's own origin checks.
CORS_ORIGINS=https://scrape.yourdomain.com

# Sent to every site you scrape. Keep a real contact in it.
USER_AGENT=WebScrapePro/1.0 (+https://github.com/reflection-swarup/webscrape-pro)

CLOUDFLARE_TUNNEL_TOKEN=eyJ...
```

`CLOUDFLARE_TUNNEL_TOKEN` grants access to your tunnel. `.env` is gitignored —
keep it that way.

Then build and start:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

The first build takes 15–25 minutes: it compiles lxml and downloads Chromium for
ARM. Later builds reuse the layers.

---

## 5. Verify

```bash
# All six services healthy.
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps

# Authentication is on. Anything other than "enabled" means .env is wrong.
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs api | grep -i "authentication"

# Nothing is listening on the host. Both should print nothing.
sudo ss -tlnp | grep -E ':8000|:3000'
```

From your laptop:

```bash
curl https://scrape.yourdomain.com/health
curl -o /dev/null -w "%{http_code}\n" https://scrape.yourdomain.com/api/v1/jobs
# expect 200 for health, 401 for jobs

curl -H "X-API-Key: <your key>" https://scrape.yourdomain.com/api/v1/jobs
# expect 200
```

Then open `https://scrape.yourdomain.com`, click **API key** in the header, paste
your key, and run the **Demo: Book catalogue** template.

### If the API will not start

```
RuntimeError: ENVIRONMENT=production requires API_KEYS to be set.
```

That guard is deliberate: it refuses to serve an unauthenticated scraper on a
public address. Set `API_KEYS` in `.env` and restart.

---

## Operating it

**Update to the latest code:**

```bash
git pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

**Add or revoke a key.** Keys are read at startup, so edit `API_KEYS` in `.env`
and restart the API and worker. Removing a pair revokes it immediately; that
key's existing jobs stay in the database, owned by a label nobody can present.

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d api worker
```

**Back up the database.** Nothing does this for you, and a delivered dataset is
worth more than the VM:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T postgres \
  pg_dump -U webscrape webscrape | gzip > backup-$(date +%F).sql.gz
```

Worth a weekly cron entry once you have paying clients.

**Watch a job run:**

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f worker
```

---

## What the production overlay changes

| | Development | Production |
|---|---|---|
| Published ports | 8000, 3000 | **none** — tunnel only |
| `ENVIRONMENT` | `development` | `production` |
| Auth with no `API_KEYS` | open | **refuses to start** |
| Memory limits | unbounded | postgres 1g, redis 256m, api 1g, worker 6g, frontend 128m |
| Ingress | direct to host | Cloudflare Tunnel, outbound only |

---

## Worth knowing

**Restrict who can reach it.** The API key stops anonymous use, but the login
page is still publicly reachable. For a demo you send to specific buyers,
**Cloudflare Access** (Zero Trust → Access → Applications) puts an email gate in
front of the whole hostname for free, and takes about five minutes.

**Chromium is the expensive part.** Rendering costs roughly 400 MB and a full
core per page. On two Ampere cores, `--concurrency=2` is the right setting;
raising it trades latency for nothing. Static scraping is far cheaper — prefer
`render: auto`, which only launches a browser when the static HTML comes back
empty.

**The 15-minute job cap is real.** A rendered page takes several seconds, so
`MAX_JOB_DURATION_SECONDS=900` will stop a large JavaScript-heavy crawl before
`MAX_PAGES_PER_JOB` does. Quote accordingly, and use **Preview** to measure
per-page yield before promising a row count.

**Keep the host patched.** You own this VM, unlike a managed platform:

```bash
sudo apt-get update && sudo apt-get upgrade -y
```
