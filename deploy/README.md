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

**prod build backend frontend** produces two local images. The migration job, poller and Telegram worker reuse the backend image. For a registry deployment, set BACKEND_IMAGE and FRONTEND_IMAGE to immutable image references, pull the images and skip the build. After a successful push build on master, CI publishes both tested images to GHCR.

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

## GitHub Actions delivery

The CI workflow exports the two tested images only on pushes to master. A separate job checks their image IDs and pushes them with the built-in GitHub token. Pull requests do not publish or deploy. Tags are sha-<full commit SHA>. The built images are also retained as a CI artifact for one day. Never copy credentials into a Docker build context.

### Configure GitHub

Create an environment named **production** and restrict deployments to master. Add these environment secrets:

| Name | Value |
| --- | --- |
| SSH_HOST | `ssh.dahsolar.uz` (without a scheme or path) |
| SSH_USER | Deployment account with Docker access |
| SSH_PRIVATE_KEY | Dedicated multiline private key usable in a non-interactive job |
| SSH_KNOWN_HOSTS | Verified known_hosts entry for SSH_HOST, including the hostname and host public key |

The runner connects through the existing Cloudflare Tunnel with `cloudflared access ssh --hostname %h`. This route uses SSH key authentication without a separate Cloudflare service token. The workflow keeps `StrictHostKeyChecking=yes` and refuses interactive prompts.

Verify the SSH host public key through a trusted server console. For example, the `SSH_KNOWN_HOSTS` entry for an Ed25519 host key has this format (replace the placeholder with the verified public key):

~~~text
ssh.dahsolar.uz ssh-ed25519 <base64-host-public-key>
~~~

Keep the production database password, Django key and Telegram token on the server.

### Release procedure

1. Prepare the server separately. The SSH account needs Bash, tar, flock, GNU coreutils, Docker and Compose. Provide ~/solar-monitoring/.env.production with mode 600. Use COMPOSE_PROFILES=telegram there only after the previous bot is stopped. Do not run duplicate pollers.
2. Verify the GHCR packages grant the repository Actions access. No long-lived registry password is required. The runner resolves both commit tags to digests before opening SSH. A temporary Docker configuration with read-only package access is transferred through SSH and removed after the job.
3. After the master build publishes both images, select **Actions → Deploy production → Run workflow → master**. The workflow uses the selected commit, so older commits without published packages cannot deploy.
4. To opt into automatic releases, set the **repository variable** SOLAR_AUTO_DEPLOY to true. Leave it unset until the server, backups and recovery procedure have been verified. Environment approval rules still apply.

The release script runs in ~/solar-monitoring with the fixed Compose project name solar-production. It pulls images, runs the migration and static collection job and waits for the services. It records the release manifest in releases/<commit SHA> and updates the current symlink only after successful checks. A failed rollout can already have changed containers or the database. The symlink is a record of success, not automatic rollback.
