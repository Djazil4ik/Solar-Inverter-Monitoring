#!/usr/bin/env bash
# Run from ~/solar-monitoring with the deployment bundle as the first argument.
set -euo pipefail
umask 077
bundle=${1:?Missing deployment bundle}
revision=$(cat "$bundle/revision")
[[ $revision =~ ^[a-f0-9]{40}$ ]]
test -s .env.production
exec 9>.deploy.lock
flock -n 9 || { echo "Another release is running" >&2; exit 1; }

release="$PWD/releases/$revision"
mkdir -p "$release"
install -m 600 "$bundle/docker-compose.prod.yml" "$release/docker-compose.prod.yml"
install -m 600 "$bundle/images.env" "$release/images.env"
# Make immutable image references take precedence over .env.production.
while IFS='=' read -r key image; do
  [[ $key =~ ^(BACKEND|FRONTEND)_IMAGE$ && $image =~ ^ghcr.io/[a-z0-9._/-]+@sha256:[a-f0-9]{64}$ ]]
  export "$key=$image"
done < "$release/images.env"
: "${BACKEND_IMAGE:?}" "${FRONTEND_IMAGE:?}"

compose() {
  docker compose --project-name solar-production --project-directory "$PWD" \
    --env-file "$PWD/.env.production" -f "$release/docker-compose.prod.yml" "$@"
}
compose config --quiet
compose pull db redis backend frontend
compose up -d --no-build --pull never --wait --wait-timeout 240
compose exec -T backend python manage.py migrate --check
compose exec -T frontend nginx -t
compose exec -T frontend wget -qO- http://127.0.0.1:8080/health/ | grep -q '"ok"'
compose exec -T poller python manage.py run_polling --help >/dev/null
ln -sfn "releases/$revision" .next-release
mv -Tf .next-release current
echo "Healthy release: $revision"
