# Solar Inverter Monitoring

Monitor Deye and DAH Solar inverters over your LAN. A Django poller reads Solarman loggers. The web dashboard, Telegram bot and Mini App share those readings, so opening another screen adds no traffic to the inverters.

The React dashboard shows live power, 12 hours of minute readings, seven days of energy statistics and a diagnostic journal. Telegram delivers fault and recovery notifications. The current interface is in Russian.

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

See [Production layout](deploy/README.md) for the separate Nginx stack.

## Quick start

Use Docker Compose v2 or later. The poller container needs a network route to each logger.

~~~sh
git clone https://github.com/Djazil4ik/Solar-Inverter-Monitoring.git
cd Solar-Inverter-Monitoring
cp -n backend/.env.example backend/.env
~~~

Set a unique `DJANGO_SECRET_KEY` and `DB_PASSWORD` in `backend/.env` using the [example](backend/.env.example). Keep existing credentials when reusing a database volume. Compose reads this file directly. No `--env-file` flag is required.

~~~sh
# Local monitoring without Telegram
docker compose up -d --build db redis backend poller frontend
docker compose ps
docker compose exec backend python manage.py createsuperuser
~~~

Wait for the backend to finish applying migrations before creating your user.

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

Verify the [register maps](backend/monitoring/configs/) against your firmware and wiring.

- Negative grid power means export. On the 5K, instantaneous export is estimated from generation. Registers 200–202 matched the site's feed-in counters without an independent meter. The logger can go offline after sunset.
- DAH battery temperature uses signed 16-bit tenths of a degree at register 277. A BMS mask identifies a flag, not its cause.
- Deye faults use F01–F64. Warnings without confirmed labels retain their register and bit positions.
- Daily statistics take the maximum recorded counter per local day. Gaps and lifetime counters mapped to daily fields can distort totals.

## Telegram

### Private bot

1. Create a bot with [BotFather](https://t.me/BotFather). Set `TELEGRAM_BOT_TOKEN` in `backend/.env` and keep it out of Git.
2. Start all six services with `docker compose up -d --build`. The aiogram 3 worker uses outbound long polling. An existing webhook must be removed before polling can start.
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

## API and operations

| Endpoint | Purpose |
| --- | --- |
| `POST /api/token/` and `POST /api/token/refresh/` | JWT login and rotation |
| `GET /api/inverters/` | Owner's devices |
| `GET /api/inverters/{id}/realtime/` | Freshness, TTL and latest reading or historical fallback |
| `GET /api/inverters/{id}/history/?hours=12` | Minute readings |
| `GET /api/inverters/{id}/stats/?days=7` | Daily counters |
| `GET /api/inverters/{id}/diagnostics/` | Active events and history, paginated with `before` |
| `POST /api/telegram/auth/` | Exchange signed launch data for Mini App access |
| `WS /ws/inverter/{id}/` | Send `{"type":"auth","token":"<access JWT>"}` within five seconds |

~~~sh
docker compose logs -f backend poller telegram
docker compose restart backend
docker compose exec backend python manage.py check
docker compose exec backend python manage.py test monitoring
docker compose exec frontend npm run build
~~~

Run `docker compose up -d` after changing container environment variables. A restart alone keeps the existing container configuration. The default Compose file uses Vite and bind mounts for development. The [production stack](deploy/README.md) serves the compiled SPA through Nginx. Before public deployment, use a production frontend build, disable Django debug mode, restrict allowed hosts, keep PostgreSQL and Redis on loopback and back up your database. The Telegram SDK loads from telegram.org.

The register maps are community-maintained and firmware-specific. This project is independent of Deye, DAH Solar and Solarman.

[MIT License](LICENSE)
