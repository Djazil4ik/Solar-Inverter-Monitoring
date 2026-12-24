#!/usr/bin/env bash
# Runs only on the GitHub runner. Never send the private SSH key.
set -euo pipefail
umask 077
for key in SSH_PRIVATE_KEY SSH_KNOWN_HOSTS SSH_HOST SSH_USER GH_TOKEN; do
  if [[ -z ${!key:-} ]]; then echo "Missing $key" >&2; exit 1; fi
done
# A pasted single-line secret can include surrounding whitespace or CRLF.
for key in SSH_HOST SSH_USER; do
  value=${!key}
  value=${value#"${value%%[![:space:]]*}"}
  printf -v "$key" '%s' "${value%"${value##*[![:space:]]}"}"
done
[[ $SSH_HOST =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]+$ ]] || { echo "Invalid SSH_HOST" >&2; exit 1; }
[[ $SSH_USER =~ ^[a-zA-Z_][a-zA-Z0-9_.-]*$ ]] || { echo "Invalid SSH_USER" >&2; exit 1; }
[[ $GITHUB_SHA =~ ^[a-f0-9]{40}$ && $GITHUB_REF == refs/heads/master ]] || {
  echo "Invalid deployment revision or ref" >&2; exit 1;
}
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
printf '%s\n' "$SSH_PRIVATE_KEY" | tr -d '\r' > "$tmp/key"
printf '%s\n' "$SSH_KNOWN_HOSTS" | tr -d '\r' > "$tmp/known_hosts"
unset SSH_PRIVATE_KEY SSH_KNOWN_HOSTS
ssh-keygen -F "$SSH_HOST" -f "$tmp/known_hosts" >/dev/null || {
  echo "No pinned SSH key for the deployment host" >&2; exit 1;
}
curl --fail --silent --show-error --location --retry 3 \
  https://github.com/cloudflare/cloudflared/releases/download/2026.12.2/cloudflared-linux-amd64 \
  --output "$RUNNER_TEMP/cloudflared"
echo "758796d8fdea3c095a6899865e50a7a80b99d12d63a6e0e881ac14dcb1da51c2  $RUNNER_TEMP/cloudflared" | sha256sum --check
chmod 755 "$RUNNER_TEMP/cloudflared"
"$RUNNER_TEMP/cloudflared" --version

export DOCKER_CONFIG="$tmp/docker"
mkdir "$DOCKER_CONFIG"
printf '%s' "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin
unset GH_TOKEN
for service in backend frontend; do
  repo="ghcr.io/${GITHUB_REPOSITORY,,}-$service"
  digest=$(docker buildx imagetools inspect "$repo:sha-$GITHUB_SHA" --format '{{.Manifest.Digest}}')
  [[ $digest =~ ^sha256:[a-f0-9]{64}$ ]]
  printf '%s_IMAGE=%s@%s\n' "${service^^}" "$repo" "$digest" >> "$tmp/images.env"
done
printf '%s\n' "$GITHUB_SHA" > "$tmp/revision"
# Stream a fixed file list. config.json holds only the job's read-only GHCR login.
tar -cf - docker-compose.prod.yml deploy/release.sh -C "$tmp" revision images.env docker/config.json |
  ssh -T -F /dev/null -i "$tmp/key" -l "$SSH_USER" \
    -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile="$tmp/known_hosts" -o GlobalKnownHostsFile=/dev/null \
    -o ConnectTimeout=25 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 \
    -o "ProxyCommand=$RUNNER_TEMP/cloudflared access ssh --hostname %h" \
    "$SSH_HOST" 'set -eu
      umask 077
      cd "$HOME/solar-monitoring"
      test -f .env.production
      staging=$(mktemp -d)
      trap "rm -rf -- \"$staging\"" EXIT
      tar -xf - -C "$staging"
      DOCKER_CONFIG="$staging/docker" bash "$staging/deploy/release.sh" "$staging"'
