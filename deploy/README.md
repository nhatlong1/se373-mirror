# BizCare deploy bundle (Portainer-first)

Portainer stacks created from the web editor cannot build this repository.
Without GitOps, a stack sees only the compose text: no checkout, no
`Dockerfile.*`, and no build context. Portainer's **Images > Build a new
image** page can build one image manually, but that build is outside the stack
and still needs the repository context. This bundle therefore separates image
build from stack deployment:

1. Let `.github/workflows/docker-release.yml` build, publish (`linux/arm64`), and
   attest the three images to GHCR (or build locally for a private registry).
2. Verify SLSA build provenance with `gh attestation verify` and pick an
   immutable tag (`sha-<short-sha>` or semver).
3. Paste `deploy/compose.yml` into Portainer, set `BIZCARE_IMAGE_TAG` and stack
   variables, and deploy.

`deploy/compose.yml` contains no `build:`, no `env_file:` path, and no relative
bind mount. Everything Portainer needs is in the stack file and its environment
variables.

> **Portainer 2.45 LTS GitOps (`main`):** To deploy directly from Git
> (`refs/heads/main`, Compose path `deploy/compose.yml`) with automatic
> polling or webhook updates, see [`deploy/PORTAINER_GITOPS.md`](PORTAINER_GITOPS.md).

## 1. Images

| Image | Dockerfile | Used by |
| --- | --- | --- |
| `api` | `deploy/Dockerfile.backend` | `api`, `mock-moc`, `mock-gym` |
| `web` | `deploy/Dockerfile.frontend` | `web` |
| `demo` | `deploy/Dockerfile.demo` | `demo` |

The backend image is reused for the two mock business APIs; the command
overrides in `compose.yml` select the workspace and port.

## 2. Automated GHCR release workflow (recommended)

`.github/workflows/docker-release.yml` builds all three images for `linux/arm64`
(matching ARM64 hosts such as Tailscale machine `oracle-vps-arm-1` /
`oracle-vps-arm-1.li-pomano.ts.net`), checks out submodules recursively so
`backend/vendored/pyvi` is included, and publishes attested images to GHCR using
the built-in `GITHUB_TOKEN`:

- **Pull requests to `main`** (for example, `staging` → `main`): verifies all
  three Dockerfiles (`api`, `web`, `demo`) in parallel with read-only
  permissions (`contents: read`) and performs **no** registry push. Pull
  requests and pushes targeting other branches (such as `staging` or feature
  branches) skip Docker builds.
- **Pushes to `main`**: builds and pushes `linux/arm64` images tagged with an
  immutable `sha-<short-sha>` tag (for example `sha-abc1234`), attaches SLSA
  build provenance attestations (`actions/attest-build-provenance`), and uploads
  per-image digest artifacts (`digest-api`, `digest-web`, `digest-demo`) plus a
  combined SHA-256 manifest artifact (`release-digests-sha256`).
- **Version tags (`v*`)**: publishes both `sha-<short-sha>` and semver tags
  (`<major>.<minor>.<patch>` and `<major>.<minor>`).
- **Manual release (`workflow_dispatch`)**: lets operators override build-time
  URLs without editing repository files locally. Because `staging` is the
  repository default branch (pre-selected by GitHub Actions in the **Run
  workflow** dialog), the workflow blocks `workflow_dispatch` runs from
  non-release refs by default — switch **Use workflow from** to `main` or a
  `v*` tag, or explicitly enable `allow_non_main_publish` to opt in.

### Build-time configuration (repository variables or `workflow_dispatch`)

`NEXT_PUBLIC_*` values are baked into `web`, and `DEMO_WIDGET_BASE_URL` is baked
into `demo` (rewriting `http://localhost:3000/embed.js` across all four demo
HTML files: `demo/moc-mien/index.html`, `demo/iron-viet/index.html`,
`demo/an-nhien/index.html`, and `demo/unauthorized/index.html`).

Configure them in **Settings > Secrets and variables > Actions > Variables**, or
supply them when running **Actions > Docker Release > Run workflow** (switch
**Use workflow from** from the `staging` default branch to `main` or a `v*`
tag, unless explicitly enabling `allow_non_main_publish`):

| Variable / `workflow_dispatch` input | Default (Tailscale ARM64 host) | Used by |
| --- | --- | --- |
| `NEXT_PUBLIC_API_BASE_URL` / `next_public_api_base_url` | `https://oracle-vps-arm-1.li-pomano.ts.net:8000` | `web` |
| `NEXT_PUBLIC_DEFAULT_WORKSPACE_ID` / `next_public_default_workspace_id` | `moc-mien-florist` | `web` |
| `NEXT_PUBLIC_USE_MOCK` / `next_public_use_mock` | `false` | `web` |
| `DEMO_WIDGET_BASE_URL` / `demo_widget_base_url` | `https://oracle-vps-arm-1.li-pomano.ts.net:3000` | `demo` |
| `allow_non_main_publish` (`workflow_dispatch` only) | `false` | Release ref guard (`validate-release-ref`) |

Published packages appear under the repository GHCR namespace:

```text
ghcr.io/nhatlong1/se373-mirror/api
ghcr.io/nhatlong1/se373-mirror/web
ghcr.io/nhatlong1/se373-mirror/demo
```

By default new GHCR packages are private. Either:

- make each package public in **Package settings > Change visibility**, or
- add `ghcr.io` as a custom registry in Portainer with a GitHub username and a
  `read:packages` token, then select that registry when creating the stack.

## 3. Verify image provenance before deploying

Every published `api`, `web`, and `demo` image digest includes a SLSA build
provenance attestation pushed to GHCR. Download the `release-digests-sha256`
artifact from the workflow run (or inspect the run summary) and verify each
image with the GitHub CLI (`gh`):

```bash
export REGISTRY=ghcr.io/nhatlong1/se373-mirror
export REPO=nhatlong1/se373-mirror
export TAG=sha-<short-sha>

for image in api web demo; do
  gh attestation verify "oci://$REGISTRY/$image:$TAG" --repo "$REPO"
done
```

To verify by exact digest from `image-digests-sha256.txt`:

```bash
gh attestation verify \
  "oci://$REGISTRY/api@sha256:<digest>" \
  --repo "$REPO"
```

## 4. Manual build fallback (optional, for local builds or a local registry)

Use this section only when building locally without GitHub Actions (for example,
pushing to a private local registry). First initialize submodules and confirm the
target architecture (`aarch64` -> `linux/arm64`):

```bash
git submodule update --init --recursive
uname -m
# x86_64  -> linux/amd64
# aarch64 -> linux/arm64
```

Set build variables from the repository root:

```bash
export REGISTRY=ghcr.io/nhatlong1/se373-mirror
export TAG="sha-$(git rev-parse --short HEAD)"
export PLATFORM=linux/arm64
export API_URL=https://oracle-vps-arm-1.li-pomano.ts.net:8000
export WEB_URL=https://oracle-vps-arm-1.li-pomano.ts.net:3000
export DEFAULT_WORKSPACE=moc-mien-florist
```

- `REGISTRY` is the image path prefix without a trailing slash.
- `TAG` must be an immutable tag (`sha-<short-sha>` or semver). `compose.yml`
  requires an explicit `BIZCARE_IMAGE_TAG` and does not fall back to `latest`.
- `PLATFORM` must match the Docker Engine that runs the containers
  (`linux/arm64` for `oracle-vps-arm-1.li-pomano.ts.net`).
- `API_URL` is the public backend origin, with no trailing slash.
- `WEB_URL` is the public web origin used by `deploy/Dockerfile.demo` to rewrite
  `http://localhost:3000/embed.js` across all four demo HTML files
  (`moc-mien`, `iron-viet`, `an-nhien`, and `unauthorized`) at build time — do
  not edit those HTML files by hand.

Build the three images from the repository root:

```bash
docker buildx build \
  --platform "$PLATFORM" \
  -f deploy/Dockerfile.backend \
  -t "$REGISTRY/api:$TAG" \
  --load \
  .

docker buildx build \
  --platform "$PLATFORM" \
  -f deploy/Dockerfile.frontend \
  --build-arg NEXT_PUBLIC_USE_MOCK=false \
  --build-arg NEXT_PUBLIC_API_BASE_URL="$API_URL" \
  --build-arg NEXT_PUBLIC_DEFAULT_WORKSPACE_ID="$DEFAULT_WORKSPACE" \
  -t "$REGISTRY/web:$TAG" \
  --load \
  .

docker buildx build \
  --platform "$PLATFORM" \
  -f deploy/Dockerfile.demo \
  --build-arg DEMO_WIDGET_BASE_URL="$WEB_URL" \
  -t "$REGISTRY/demo:$TAG" \
  --load \
  .
```

The demo domain (`oracle-vps-arm-1.li-pomano.ts.net`) must also be in the
workspace widget allowlist; see `docs/DEPLOY_CLOUD.md` section 7.

## 5. Publish to a local registry (optional)

Use this when Portainer cannot reach GHCR or when you want everything on the
same private network.

Start a registry on the Docker host:

```bash
docker run -d \
  --name bizcare-registry \
  --restart unless-stopped \
  -p 5000:5000 \
  -v bizcare-registry:/var/lib/registry \
  registry:2
```

Use a registry path that the Docker Engine can resolve:

```bash
export REGISTRY=localhost:5000/bizcare
```

`localhost:5000` works only when the build and the Docker Engine that runs the
containers are on the same host. For a remote Engine, use the host DNS name or
Tailscale address, for example `oracle-vps-arm-1.li-pomano.ts.net:5000/bizcare`,
and make port 5000 reachable on the private network.

If the registry uses plain HTTP, add it to the Docker Engine configuration on
every engine that pushes or pulls the images. Merge this key into
`/etc/docker/daemon.json`; do not replace existing keys:

```json
{
  "insecure-registries": ["oracle-vps-arm-1.li-pomano.ts.net:5000"]
}
```

Restart Docker after the change. Restarting Docker also restarts containers
with restart policies, so plan a window. Then build and push with the
`REGISTRY` value above.

The name is resolved by the Docker Engine, not by the Portainer browser. A
registry at `localhost:5000` on your laptop is not reachable as
`localhost:5000` from a remote Portainer agent.

## 6. Deploy in Portainer

Target a Docker Standalone environment (such as `oracle-vps-arm-1.li-pomano.ts.net`,
`linux/arm64`). The stack uses `container_name`, `depends_on` health conditions,
and `restart` policies that a Swarm stack does not support.

1. Open **Stacks > Add stack**.
2. Choose **Web editor**.
3. Name the stack `bizcare-app`.
4. Paste `deploy/compose.yml`.
5. Add stack environment variables. Use `deploy/.env.example` as the complete
   template (paste the keys, or use **Load variables from .env file**), or add
   the minimum set below. `BIZCARE_IMAGE_TAG` is **required** (for example
   `sha-abc1234` or `1.0.0`); the stack fails fast if it is unset.
6. If GHCR packages are private, select the GHCR registry credentials in the
   stack creation form.
7. Deploy the stack.

Minimum environment for an OpenAI-backed demo on `oracle-vps-arm-1.li-pomano.ts.net`:

```dotenv
BIZCARE_IMAGE_REGISTRY=ghcr.io/nhatlong1/se373-mirror
BIZCARE_IMAGE_TAG=sha-<short-sha>
BIZCARE_BIND_ADDRESS=127.0.0.1

QDRANT_URL=https://qdrant.example.com
QDRANT_API_KEY=replace-me
FS_S3_ENDPOINT=https://s3.example.com
SEAWEEDFS_ACCESS_KEY=replace-me
SEAWEEDFS_SECRET_KEY=replace-me
EMBEDDING_ENDPOINT=https://embedding.example.com/v1
EMBEDDING_MODEL=embeddinggemma

MODEL_PROVIDER=openai
MODEL_ID=gpt-4o-mini
OPENAI_API_KEY=replace-me
OPENAI_BASE_URL=https://api.openai.com/v1

APP_ENV=development
APP_CORS_ORIGINS=https://oracle-vps-arm-1.li-pomano.ts.net:3000,https://oracle-vps-arm-1.li-pomano.ts.net:8080
PUBLIC_BASE_URL=https://oracle-vps-arm-1.li-pomano.ts.net:8000
UC02_AGENT=agents.uc02_faq.agent:create
```

Set `APP_ENV=production` for a real production deployment. That also disables
the demo auth fixtures. Keep `PENDING_ACTION_KEY` stable once Meta tokens or
pending actions exist; if it is blank, the backend generates a key file inside
the `bizcare-data` volume.

The first API start runs knowledge reconciliation and can take several
minutes. Portainer shows the container as starting or unhealthy during that
window; check the API logs before assuming a crash.

### Ports and reverse proxy

`compose.yml` publishes:

| Service | Host default | Container |
| --- | --- | --- |
| `api` | `127.0.0.1:8000` | `8000` |
| `web` | `127.0.0.1:3000` | `3000` |
| `demo` | `127.0.0.1:8080` | `8080` |

Use a reverse proxy on the Docker host and point it at those loopback ports.
For a proxy container, attach it to the `bizcare-app` network and use the
service names `api:8000`, `web:3000`, and `demo:8080`; no published ports are
required for that case.

`deploy/Caddyfile` is a reference for a separate Caddy deployment. Caddy is not
part of `compose.yml`, because a Portainer web-editor stack cannot mount the
relative `Caddyfile`. If the API is behind a proxy, disable response buffering
for the chat stream; the reference Caddyfile uses `flush_interval -1`.

The web image already contains the public API URL. Changing
`NEXT_PUBLIC_API_BASE_URL` in Portainer does nothing after the image is built;
rebuild and push the `web` image instead.

## 7. Local CLI with the same images

```bash
cp deploy/.env.example deploy/.env
# edit deploy/.env
docker compose --env-file deploy/.env -f deploy/compose.yml up -d
```

There is no `--build` step in the compose file. Build and push the images
first, then start the stack. To use a local registry, set
`BIZCARE_IMAGE_REGISTRY=localhost:5000/bizcare` in `deploy/.env`.

To inspect the mock APIs directly, use the optional debug override. It
publishes only the mock ports and binds them to loopback:

```bash
docker compose \
  --env-file deploy/.env \
  -f deploy/compose.yml \
  -f deploy/compose.host-proxy.yml \
  up -d
```

The mock admin endpoints are unauthenticated. Do not expose those ports on a
public interface.

## 8. Update a deployed stack

1. Merge to `main` (or push a `v*` tag / trigger `workflow_dispatch` after
   switching **Use workflow from** from `staging` to `main` or a `v*` tag) so
   `.github/workflows/docker-release.yml` publishes a new immutable tag.
2. Verify provenance with `gh attestation verify` against the new tag or digest.
3. In Portainer, update `BIZCARE_IMAGE_TAG` in the stack environment to the new
   immutable tag (for example `sha-<new-short-sha>` or `1.0.1`).
4. Update the stack and let Portainer pull and recreate the containers.

A plain container restart does not re-pull an image. Because `compose.yml`
requires an explicit immutable `BIZCARE_IMAGE_TAG`, changing the tag guarantees
Portainer pulls the exact target release.

> **Upgrading from an older root-container release:** The hardened backend
> containers (`api`, `mock-moc`, `mock-gym`) run as non-root `appuser`
> (`10001:10001`). Before upgrading an existing stack in place, stop the stack
> and run `chown -R 10001:10001` once on the four existing named volumes
> (`bizcare-data`, `bizcare-workspaces`, `bizcare-traces`,
> `bizcare-mock-state`). See [`deploy/PORTAINER_GITOPS.md`](PORTAINER_GITOPS.md)
> for the exact migration command.

## 9. Connect to the infrastructure stack

`backend/compose.yml` is the separate Qdrant and SeaweedFS stack. The app stack
does not join its network automatically.

Use one of these options:

1. Publish the infrastructure ports on an address the app can reach, such as a
   Tailscale IP, and put those URLs in `QDRANT_URL` and `FS_S3_ENDPOINT`.
2. Put both stacks on the same Docker network. Deploy `backend/compose.yml`
   first so `bizcare_default` exists. Merge these keys into the existing app
   compose file; do not append a second `services:` block:

   ```yaml
   networks:
     infra:
       external: true
       name: bizcare_default

   services:
     api:
       networks:
         - default
         - infra
   ```

   Then use `QDRANT_URL=http://bizcare-qdrant:6333` and
   `FS_S3_ENDPOINT=http://bizcare-fs-s3:8333`.

`FS_S3_BOOTSTRAP_ACCESS_KEY` and `FS_S3_BOOTSTRAP_SECRET_KEY` are only the
fail-closed bootstrap identity for SeaweedFS. Create a real S3 identity in the
SeaweedFS admin console and use that access key and secret for the app.

## 10. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `set BIZCARE_IMAGE_TAG to an immutable release tag` | `BIZCARE_IMAGE_TAG` is unset or empty. Set it to a published `sha-<short-sha>` or semver tag from `.github/workflows/docker-release.yml`. |
| `pull access denied` or `unauthorized` | GHCR package is private. Add `ghcr.io` registry credentials in Portainer or make the package public. |
| `manifest unknown` | The tag was not pushed, or `BIZCARE_IMAGE_REGISTRY` points at the wrong path. |
| `exec format error` | Image architecture does not match the Docker host. The release workflow builds `linux/arm64` for ARM64 hosts (`oracle-vps-arm-1.li-pomano.ts.net`); for x86_64 hosts rebuild with `--platform linux/amd64`. |
| `build` is not supported | The stack still contains a `build:` section. Use the prebuilt images and the new `compose.yml`. |
| `env file not found` | The stack still references `backend.prod.env`. Remove it; set stack environment variables instead. |
| `port is already allocated` | Another container uses 8000, 3000, or 8080. Change `API_PORT`, `WEB_PORT`, or `DEMO_PORT`. |
| `connection refused` to a local registry | The registry address is not reachable by the Docker Engine, or plain HTTP is not in `insecure-registries`. |
| Web calls wrong API origin | The `web` image was built with a different `NEXT_PUBLIC_API_BASE_URL`. Re-run **Docker Release** (`workflow_dispatch` on `main` or a `v*` tag — switch from the `staging` default branch) or update repository variable `NEXT_PUBLIC_API_BASE_URL`. |
| Demo widget loads wrong origin | Re-run **Docker Release** (`workflow_dispatch` on `main` or a `v*` tag — switch from the `staging` default branch) with `demo_widget_base_url` (or build `deploy/Dockerfile.demo` with `--build-arg DEMO_WIDGET_BASE_URL=https://oracle-vps-arm-1.li-pomano.ts.net:3000`). |
| API unhealthy after deploy | A required environment variable is missing, or the knowledge services are unreachable. Check `bizcare-api` logs. |
| Chat stream stalls behind a proxy | Disable proxy buffering for the API route; the reference Caddyfile uses `flush_interval -1`. |

## 11. Files

| File | Purpose |
| --- | --- |
| `README.md` | This build and deployment walkthrough. |
| `PORTAINER_GITOPS.md` | Step-by-step Portainer 2.45 LTS GitOps guide for `refs/heads/main`. |
| `validate_portainer_gitops.py` | CI and local validator for Portainer GitOps Compose and `.env.example` rules. |
| `compose.yml` | Portainer stack. Prebuilt images only. |
| `Dockerfile.backend` | Backend and mock API image. |
| `Dockerfile.frontend` | Next.js web image. |
| `Dockerfile.demo` | Static demo sites image. |
| `.env.example` | Full stack environment template for Portainer and the local CLI. |
| `backend.prod.env.example` | Backend-only reference values. Not loaded automatically. |
| `compose.host-proxy.yml` | Optional local debug override for the mock API ports. Not used by Portainer. |
| `Caddyfile` | Reference for a separate reverse proxy. Not used by `compose.yml`. |
