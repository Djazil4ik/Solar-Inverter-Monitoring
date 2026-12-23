# Production layout

This stack expects a trusted TLS proxy or tunnel on the same machine. It uses its own Compose project, network, database, Redis and static volumes. Do not run two pollers against the same hardware or two long-polling clients against the same bot token.

## Local build and verification

From the repository root, copy the template once and edit the resulting file. Keep it private. Use a random Django secret of at least 50 characters and a unique database password. For a local rehearsal set PUBLIC_HOST to localhost, choose an unused HTTP_PORT and leave TELEGRAM_BOT_TOKEN blank.

~~~sh
cp -n .env.production.example .env.production
chmod 600 .env.production
# Edit .env.production before continuing.
prod() { docker compose --env-file .env.production -f docker-compose.prod.yml "$@"; }
prod config -q
prod pull db redis
prod build backend frontend
prod up -d --no-build --pull never --wait
prod ps -a
prod exec backend python manage.py check --deploy
prod exec backend python manage.py makemigrations --check --dry-run
prod logs --tail 40 migrate backend frontend
~~~

The deploy check reports W005 and W021. HSTS applies to the configured host only. Review subdomain HTTPS coverage before considering includeSubDomains or preload. Jazzmin supplies the first matching admin scripts for cancel.js and popup_response.js, so collectstatic skips Django's two duplicates.

The monitoring test suite uses Django's regular test settings and creates a separate test database. Run it on an isolated stack with a test database role that can create databases.

~~~sh
prod exec -T -e CORS_ALLOWED_ORIGINS=https://localhost backend python manage.py test monitoring --settings=core.settings --noinput
~~~

The database and Redis digests pin the tested PG16 and Redis 7 images. Review the TimescaleDB version and back up the database before changing either digest. Use **prod down** to stop the project without removing volumes.

**prod build backend frontend** produces two local images. The migration job, poller and Telegram worker reuse the backend image. For a registry deployment, set BACKEND_IMAGE and FRONTEND_IMAGE to immutable image references, pull the images and skip the build. This repository does not automatically publish images.

## Network and secrets

- Only Nginx listens on the host, at 127.0.0.1:8088 by default. The database and Redis have no published ports.
- Route the public HTTPS hostname to that local listener. The proxy must preserve the host, overwrite X-Forwarded-Proto with https and support WebSocket upgrades. Redirect HTTP at the TLS edge. Direct HTTP requests to Django redirect to HTTPS except for /health/.
- PUBLIC_HOST is a bare hostname. Confirm TLS and DNS before enabling a public route. Django sets secure cookies and a one-hour HSTS policy.
- GET /health/ checks PostgreSQL and Redis through Django. It does not check inverter reachability. A failed database or Redis check returns 503.
- The one-shot migration service runs migrations and collectstatic before the application starts. Nginx serves the collected Django admin files read-only. No source bind mounts are used.
- With a dedicated token, enable the bot using **prod --profile telegram up -d --no-build --wait**. The backend also needs that token for Mini App signature checks. Configure the Telegram menu URL separately.

## Python dependencies

Update backend/requirements.in for runtime dependencies. Run these commands inside a separate Python 3.12 build environment with Git and a compiler available. Keep the generated lock file under version control.

~~~sh
cd backend
python -m pip install -r requirements-dev.in
pip-compile --no-emit-index-url --no-emit-trusted-host --output-file=requirements.txt --strip-extras requirements.in
~~~

The development Compose file keeps the Vite server and bind mounts. The production frontend uses npm ci and npm run build. Only the compiled output is copied into Nginx.
