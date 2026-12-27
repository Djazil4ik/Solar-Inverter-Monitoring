# Solar Inverter Monitoring

[![CI](https://github.com/Djazil4ik/Solar-Inverter-Monitoring/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/Djazil4ik/Solar-Inverter-Monitoring/actions/workflows/ci.yml)
[Release v1.0.0](https://github.com/Djazil4ik/Solar-Inverter-Monitoring/releases/tag/v1.0.0) · [Quick start](#quick-start) · [Supported installations](#supported-installations) · [Production guide](deploy/README.md)

Self-hosted monitoring for Deye and DAH Solar inverters. A Django worker polls Solarman loggers directly over the local network. The dashboard, Telegram bot and Mini App share the same readings, so opening another screen adds no traffic to the inverters. Local polling and storage work without a Solarman cloud account.

The React dashboard shows live power, a 12-hour chart at one-minute resolution, seven days of energy totals and a journal of faults, warnings and recoveries. The interface is in Russian. Telegram is optional and requires internet access.

![Deye 6K hybrid with two PV strings, battery, grid and energy charts](screenshots/dashboard-1.png)

| Mobile browser | Telegram Mini App |
| :---: | :---: |
| <img src="screenshots/mobile.png" alt="Mobile Deye dashboard" width="320"> | <img src="screenshots/mini-app.png" alt="DAH Solar Mini App layout" width="320"> |

<details>
<summary>DAH Solar 12K and Deye 5K desktop views</summary>

![Three-phase hybrid dashboard](screenshots/dashboard-2.png)
![String inverter with a single string on PV2](screenshots/dashboard-3.png)

</details>

Playwright captured the actual UI with simulated readings and fictitious serial numbers. The Mini App preview emulates the Telegram WebView without the native chat interface.

## Quick start

Install Docker with Compose v2 or later. You need the logger's serial number, LAN address and a network route from the poller container to its TCP port. Run only one poller per logger. If you already have a production installation, use a separate device for local testing.

~~~sh
git clone --branch v1.0.0 https://github.com/Djazil4ik/Solar-Inverter-Monitoring.git
cd Solar-Inverter-Monitoring
cp -n backend/.env.example backend/.env
~~~

Set a unique `DJANGO_SECRET_KEY` and `DB_PASSWORD` in `backend/.env` using the [example](backend/.env.example). Keep existing credentials when reusing a database volume. Compose reads this file directly. No `--env-file` flag is required.

~~~sh
# Local monitoring without Telegram
docker compose up -d --build db redis backend poller frontend
docker compose ps
docker compose logs --tail=30 backend
~~~

Once the backend has applied migrations and started Daphne, check the database and Redis connection, then create the first account.

~~~sh
curl -fsS http://127.0.0.1:8000/health/
docker compose exec backend python manage.py createsuperuser
~~~

A healthy response is `{"status": "ok"}`. The health check does not contact an inverter.

1. Open [Django admin](http://127.0.0.1:8000/admin/) and add an inverter under Monitoring.
2. Assign its owner. Enter the **logger serial number**, logger LAN address and TCP port (usually `8899`). The logger and inverter can have different serial numbers.
3. Set `config_name` using the table below, without `.yaml`. Enable the inverter and save.
4. Sign in to the [dashboard](http://127.0.0.1:5173/dashboard) as the owner. The poller reloads the device list every 60 seconds.

## Supported installations

| Model | `config_name` | Configuration |
| --- | --- | --- |
| Deye SUN-6K-SG05LP1-EU | `deye_sun-6k-sg05lp1-eu` | Single-phase hybrid, two PV strings, battery and load |
| Deye SUN-5K-G05P1-EU-AM2 | `deye_sun-5k-g05p1-eu-am2` | Single-phase string inverter, PV2 only, no local load or battery |
| DAH Solar DHN-LVEH3P12K-EU-G1 | `dahsolar_dhn-lveh3p12k-eu-g1` | Three-phase hybrid, PV1 only, battery and BMS flags |

These [register maps](backend/monitoring/configs/) reflect the firmware and wiring of three physical installations. Check the logger model, PV inputs and meter placement before reusing a map. Power is in watts, energy in kWh and negative grid power indicates export.

## How to read the measurements

The poller keeps live readings in Redis for 45 seconds. If a reading expires, the realtime endpoint returns the last stored minute with `online: false` when history is available. Check the timestamp before treating a value as current. A grid-only inverter can go offline after sunset.

Daily statistics use the `Asia/Tashkent` calendar day. The two Deye models can still report yesterday's values after midnight or at morning startup. The [Deye statistics query](backend/monitoring/deye_energy.py) takes the last valid reading **per counter** for each day. Once a reset arrives, even a zero replaces yesterday's higher value. This does not rewrite historical samples.

| Installation | How energy is measured | Limitations |
| --- | --- | --- |
| Deye 6K hybrid | Register 108 gives daily PV generation. Registers 96–97 give lifetime PV generation, low word first. Both use 0.1 kWh units. | Older samples used register 60, which can go negative at night. The daily query ignores legacy unsigned negative readings. Register 84 reports daily consumption and can differ from the Solarman app. |
| Deye 5K grid-tied | Register 60 gives daily generation. Registers 200–202 are used for daily and lifetime feed-in at this site. | With no local load, instantaneous export is estimated from generation. The feed-in mapping has no independent meter verification. The dashboard hides the battery panel when the original readings contain no battery voltage or state of charge. |
| DAH Solar 12K hybrid | The poller reads holding registers 485–504 together. It tracks whole-kWh changes in 488 (generation), 493 (import), 498 (export) and 503 (consumption). | Block boundaries matter on the tested firmware. Only the change in register 488 has been verified. Its absolute value differs from the lifetime yield in Solarman. |

### DAH Solar day boundaries

The [daily calculation](backend/monitoring/dah_energy.py) stores a separate PostgreSQL checkpoint for each inverter. A poller restart can recover the counters even before the first minute has been written to history. The `daily_quality` field in `raw_metrics` explains how the day was measured.

| Value | Meaning |
| --- | --- |
| `midnight` | The baseline comes from the first minute of the local day. |
| `estimated` | A nearby reading before midnight bridges a gap. Both readings must be within 15 minutes of midnight. |
| `partial` | A baseline is missing, the gap is too long or a counter decreased. Only observed increases are counted. |

When upgrading, older DAH rows without this quality field remain in history but are excluded from daily statistics. A first installation or upgrade during the day can leave the first day's production incomplete.

### Diagnostics

Deye faults use F01–F64. Unconfirmed warning codes retain their register and bit positions. DAH battery temperature is signed at register 277 in tenths of a degree. A BMS flag records the reported condition without assigning an unverified cause. The journal links a recovery to its original incident.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The dashboard is empty | Check the device owner, active flag and exact map name in Django admin. Allow one device refresh interval. |
| The dashboard shows an old reading | Check the timestamp and poller logs. Verify the logger serial number, LAN route and TCP port. A healthy web service can coexist with an offline logger. |
| A Deye total looks like yesterday’s reading | Wait for the device to reset and the first new minute to reach history. On the 5K this can happen when it connects to the grid in the morning. |
| The first DAH day looks incomplete | Check `raw_metrics.daily_quality` in the realtime response. An upgrade cannot recover a baseline that the previous map never recorded. |

## Telegram

### Private bot

1. Create a bot with [BotFather](https://t.me/BotFather). Set `TELEGRAM_BOT_TOKEN` in `backend/.env` and keep it out of Git.
2. Run `docker compose up -d --build backend telegram` after the local quick start. Use one bot worker per token. The aiogram 3 worker uses outbound long polling. An existing webhook must be removed before polling can start.
3. In the signed-in browser dashboard, choose **Telegram → Подключить Telegram → Открыть Telegram**. Press **Start** in the private chat. The single-use link expires in five minutes. Generating another link invalidates the previous one.
4. Send `/start` and select an inverter. **Диагностика** opens active incidents and history. **Уведомления** controls faults, warnings and recoveries for this recipient. Revoke individual accounts from the website.

Each transition queues a delivery for each eligible subscriber in the same database transaction. The worker checks every three seconds and retries transient failures in order per recipient. Recoveries include incident duration. Disabling a category cancels pending deliveries while preserving the journal. A crash between Telegram accepting a message and the database recording success can cause a duplicate.

### Mini App

Serve the frontend over public HTTPS. Proxy `/api/` and `/ws/` to Django, including WebSocket upgrades. In BotFather, set the bot's **Menu Button** to `https://YOUR-DOMAIN/dashboard`. Update it when a temporary tunnel changes. The menu URL lives in Telegram.

The Mini App expands to the available height and respects Telegram safe areas. Django verifies signed `initData` and accepts launch data up to five minutes old. Only linked, active accounts receive a read-only access token. It stays in memory for up to one hour. Reopen the app to sign in again. Unlinking blocks subsequent API requests and stops live readings on the next WebSocket update.

## Architecture

~~~mermaid
flowchart LR
    L[Solarman loggers] -->|Modbus| P[Django poller]
    P -->|Readings and checkpoints| R[(Redis)]
    P -->|Minute history and diagnostics| D[(PostgreSQL + TimescaleDB)]
    R --> A[Django REST + Channels]
    D --> A
    A -->|REST and WebSocket| UI[React dashboard and Mini App]
    R --> T[Telegram worker]
    D -->|Delivery queue| T
    T -->|Cards and alerts| C[Private Telegram chat]
~~~

- **Poller** reads active devices independently at a default 10-second interval with a 30-second timeout.
- **Redis** backs Django Channels, expires live readings after 45 seconds and keeps incomplete minute checkpoints for up to 24 hours. AOF is enabled.
- **TimescaleDB** stores minute averages for power and the latest available values for counters and state of charge. Compression targets chunks older than two days. It does not delete history.
- **Django** scopes readings to the owner. Daily statistics use `Asia/Tashkent`. The poller and bot run as management commands without Celery.

## API and WebSocket

| Endpoint | Purpose |
| --- | --- |
| `GET /health/` | PostgreSQL and Redis readiness |
| `POST /api/token/` and `POST /api/token/refresh/` | JWT login and refresh |
| `GET /api/inverters/` | Owner's devices |
| `GET /api/inverters/{id}/realtime/` | Freshness, TTL and latest reading or historical fallback |
| `GET /api/inverters/{id}/history/?hours=12` | Minute readings |
| `GET /api/inverters/{id}/stats/?days=7` | Daily counters |
| `GET /api/inverters/{id}/diagnostics/` | Active events and history, paginated with `before` |
| `POST /api/telegram/auth/` | Exchange signed launch data for Mini App access |
| `WS /ws/inverter/{id}/` | Send `{"type":"auth","token":"<access JWT>"}` within five seconds |

## Development and testing

Use a development stack with an isolated database and a role that can create test databases. The monitoring suite covers register decoding, day boundaries, crash recovery, API ownership, WebSocket access, diagnostics and Telegram delivery.

~~~sh
docker compose logs --tail=50 backend poller
docker compose exec backend python manage.py check
docker compose exec backend python manage.py makemigrations --check --dry-run
docker compose exec backend python manage.py test monitoring --noinput
docker compose exec frontend npm run build
~~~

The default Compose file uses Vite and source bind mounts. After changing environment variables, run `docker compose up -d` with the affected service names to recreate them. A restart alone keeps the previous environment.

## Production and releases

Follow the [production guide](deploy/README.md) for the separate [production Compose stack](docker-compose.prod.yml). Nginx serves the compiled React app and Django static files. Only Nginx publishes a host port, on `127.0.0.1:8088` by default. Put an HTTPS proxy or tunnel in front of it with WebSocket support. Keep the production environment file private and back up PostgreSQL before upgrades.

[GitHub Actions](.github/workflows/ci.yml) builds both images, starts an isolated stack, applies migrations, runs the monitoring tests and checks the frontend, admin assets and API authentication. Successful pushes to `master` publish the tested images to GitHub Container Registry with the full commit SHA.

~~~text
ghcr.io/djazil4ik/solar-inverter-monitoring-backend:sha-<commit>
ghcr.io/djazil4ik/solar-inverter-monitoring-frontend:sha-<commit>
~~~

A Git release tag identifies the source revision. Use its commit SHA for the container tags. [Manual deployment](.github/workflows/deploy.yml) and optional automatic deployment resolve those tags to immutable image digests. Automatic deployment requires the repository variable `SOLAR_AUTO_DEPLOY=true` and the configured `production` environment.

The register maps are community-maintained and firmware-specific. This project is independent of Deye, DAH Solar and Solarman.

[MIT License](LICENSE)
