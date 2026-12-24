# BizCare deploy bundle (Portainer-first)

Portainer stacks created from the web editor cannot build this repository.
Without GitOps, a stack sees only the compose text: no checkout, no
`Dockerfile.*`, and no build context. Portainer's **Images > Build a new
image** page can build one image manually, but that build is outside the stack
and still needs the repository context. This bundle therefore separates image
build from stack deployment:

1. Build three images on a machine with Docker.
2. Push them to GHCR or to a local registry.
3. Paste `deploy/compose.yml` into Portainer and let it pull the images by name.

`deploy/compose.yml` contains no `build:`, no `env_file:` path, and no relative
bind mount. Everything Portainer needs is in the stack file and its environment
variables.

> **Portainer 2.45 LTS GitOps (`staging`):** To deploy directly from Git
> (`refs/heads/staging`, Compose path `deploy/compose.yml`) with automatic
> polling or webhook updates, see [`deploy/PORTAINER_GITOPS.md`](PORTAINER_GITOPS.md).

## 1. Images

| Image | Dockerfile | Used by |
| --- | --- | --- |
| `api` | `deploy/Dockerfile.backend` | `api`, `mock-moc`, `mock-gym` |
| `web` | `deploy/Dockerfile.frontend` | `web` |
| `demo` | `deploy/Dockerfile.demo` | `demo` |

The backend image is reused for the two mock business APIs; the command
overrides in `compose.yml` select the workspace and port.

## 2. Prerequisites

- A Docker Engine host where your account can build images and push to the
  registry. The commands below were not executed while preparing this guide;
  run them on the host that will build the images.
- A checkout with submodules:

  ```bash
  git submodule update --init --recursive
  ```

- A registry reachable by the Docker Engine that Portainer manages.
- The CPU architecture of that Docker Engine. On the target host:

  ```bash
  uname -m
  # x86_64  -> linux/amd64
  # aarch64 -> linux/arm64
  ```

The commands below use POSIX shell. On Windows, run them in Git Bash or WSL.

## 3. Set build variables

Run from the repository root:

```bash
export REGISTRY=ghcr.io/se373agenticengineering/nhom-02
export TAG="$(git rev-parse --short HEAD)"
export PLATFORM=linux/amd64
export API_URL=https://api.example.com
export DEFAULT_WORKSPACE=moc-mien-florist
```

- `REGISTRY` is the image path prefix. Do not add a trailing slash.
- `TAG` should be immutable for a real deployment. A git SHA or a date is
  better than `latest`.
- `PLATFORM` must match the Docker Engine that runs the containers. Use
  `linux/arm64` for an ARM host.
- `API_URL` is the public backend origin, with no trailing slash.
- `DEFAULT_WORKSPACE` is the workspace the web app opens by default.

## 4. Build the images

Run from the repository root. The backend context needs `backend/`, `vendor/`,
and `mock_apis/`; the frontend context needs `frontend/`; the demo context
needs `demo/`.

Before building `demo`, edit the two sample sites so the widget points at the
public web origin, not `http://localhost:3000`:

```text
demo/moc-mien/index.html
demo/iron-viet/index.html
```

Change the `embed.js` script URL to `https://app.example.com/embed.js` (or your
actual web origin). The demo image copies those files as-is. The bundled
`demo/unauthorized/index.html` test page also hardcodes
`http://localhost:3000/embed.js`; update it or exclude it before publishing.
The demo domain must also be in the workspace widget allowlist; see
`docs/DEPLOY_CLOUD.md` section 7.

Build the backend image:

```bash
docker build \
  --platform "$PLATFORM" \
  -f deploy/Dockerfile.backend \
  -t "$REGISTRY/api:$TAG" \
  .
```

Build the frontend image. `NEXT_PUBLIC_*` values are baked into the Next.js
build, so they must be correct here:

```bash
docker build \
  --platform "$PLATFORM" \
  -f deploy/Dockerfile.frontend \
  --build-arg NEXT_PUBLIC_USE_MOCK=false \
  --build-arg NEXT_PUBLIC_API_BASE_URL="$API_URL" \
  --build-arg NEXT_PUBLIC_DEFAULT_WORKSPACE_ID="$DEFAULT_WORKSPACE" \
  -t "$REGISTRY/web:$TAG" \
  .
```

Build the demo image:

```bash
docker build \
  --platform "$PLATFORM" \
  -f deploy/Dockerfile.demo \
  -t "$REGISTRY/demo:$TAG" \
  .
```

If the build host has a different architecture from the deployment host, use
`docker buildx build --platform "$PLATFORM" --load` instead of `docker build`,
or build on the deployment host. For a multi-architecture GHCR manifest, use
`docker buildx build --platform linux/amd64,linux/arm64 --push`.

## 5. Publish to GHCR (default)

Create a GitHub token that can write packages:

- Classic token: `write:packages` and `read:packages`, plus `repo` when the
  repository is private.
- Fine-grained token: repository access plus `Packages: Read and write`.

Log in and push:

```bash
export GHCR_USER=<github-user>
export GHCR_TOKEN=<token>

echo "$GHCR_TOKEN" | docker login ghcr.io -u "$GHCR_USER" --password-stdin

for image in api web demo; do
  docker push "$REGISTRY/$image:$TAG"
done
```

The first push creates three packages under the repository namespace:

```text
ghcr.io/se373agenticengineering/nhom-02/api
ghcr.io/se373agenticengineering/nhom-02/web
ghcr.io/se373agenticengineering/nhom-02/demo
```

By default new GHCR packages are private. Either:

- make each package public in **Package settings > Change visibility**, or
- add `ghcr.io` as a custom registry in Portainer with a GitHub username and a
  `read:packages` token, then select that registry when creating the stack.

If you also want a moving `latest` tag:

```bash
for image in api web demo; do
  docker tag "$REGISTRY/$image:$TAG" "$REGISTRY/$image:latest"
  docker push "$REGISTRY/$image:latest"
done
```

## 6. Publish to a local registry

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
Tailscale address, for example `registry.example.com:5000/bizcare`, and make
port 5000 reachable on the private network.

If the registry uses plain HTTP, add it to the Docker Engine configuration on
every engine that pushes or pulls the images. Merge this key into
`/etc/docker/daemon.json`; do not replace existing keys:

```json
{
  "insecure-registries": ["registry.example.com:5000"]
}
```

Restart Docker after the change. Restarting Docker also restarts containers
with restart policies, so plan a window. Then build and push with the
`REGISTRY` value above.

The name is resolved by the Docker Engine, not by the Portainer browser. A
registry at `localhost:5000` on your laptop is not reachable as
`localhost:5000` from a remote Portainer agent.

## 7. Deploy in Portainer

Target a Docker Standalone environment. The stack uses `container_name`,
`depends_on` health conditions, and `restart` policies that a Swarm stack does
not support.

1. Open **Stacks > Add stack**.
2. Choose **Web editor**.
3. Name the stack `bizcare-app`.
4. Paste `deploy/compose.yml`.
5. Add stack environment variables. Use `deploy/.env.example` as the complete
   template (paste the keys, or use **Load variables from .env file**), or add
   the minimum set below.
6. If GHCR packages are private, select the GHCR registry credentials in the
   stack creation form.
7. Deploy the stack.

Minimum environment for an OpenAI-backed demo:

```dotenv
BIZCARE_IMAGE_REGISTRY=ghcr.io/se373agenticengineering/nhom-02
BIZCARE_IMAGE_TAG=<the-tag-you-pushed>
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
APP_CORS_ORIGINS=https://app.example.com,https://demo.example.com
PUBLIC_BASE_URL=https://api.example.com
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
| `demo` | `127.0.0.1:8080` | `80` |

Use a reverse proxy on the Docker host and point it at those loopback ports.
For a proxy container, attach it to the `bizcare-app` network and use the
service names `api:8000`, `web:3000`, and `demo:80`; no published ports are
required for that case.

`deploy/Caddyfile` is a reference for a separate Caddy deployment. Caddy is not
part of `compose.yml`, because a Portainer web-editor stack cannot mount the
relative `Caddyfile`. If the API is behind a proxy, disable response buffering
for the chat stream; the reference Caddyfile uses `flush_interval -1`.

The web image already contains the public API URL. Changing
`NEXT_PUBLIC_API_BASE_URL` in Portainer does nothing after the image is built;
rebuild and push the `web` image instead.

## 8. Local CLI with the same images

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

## 9. Update a deployed stack

1. Build and push a new immutable tag.
2. In Portainer, change `BIZCARE_IMAGE_TAG` in the stack environment.
3. Update the stack and let Portainer recreate the containers.

A plain container restart does not re-pull an image. With `latest`, use the
stack's re-pull image option (or recreate the stack) after every push. With an
immutable tag, change `BIZCARE_IMAGE_TAG` and update the stack.

## 10. Connect to the infrastructure stack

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

## 11. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `pull access denied` or `unauthorized` | GHCR package is private. Add `ghcr.io` registry credentials in Portainer or make the package public. |
| `manifest unknown` | The tag was not pushed, or `BIZCARE_IMAGE_REGISTRY` points at the wrong path. |
| `exec format error` | Image architecture does not match the Docker host. Rebuild with the correct `PLATFORM`. |
| `build` is not supported | The stack still contains a `build:` section. Use the prebuilt images and the new `compose.yml`. |
| `env file not found` | The stack still references `backend.prod.env`. Remove it; set stack environment variables instead. |
| `port is already allocated` | Another container uses 8000, 3000, or 8080. Change `API_PORT`, `WEB_PORT`, or `DEMO_PORT`. |
| `connection refused` to a local registry | The registry address is not reachable by the Docker Engine, or plain HTTP is not in `insecure-registries`. |
| Web calls `api.example.com` | The `web` image was built with the default API URL. Rebuild it with the correct `NEXT_PUBLIC_API_BASE_URL`. |
| Demo widget loads `localhost:3000` | Edit `demo/moc-mien/index.html`, `demo/iron-viet/index.html`, and `demo/unauthorized/index.html` before building the demo image. |
| API unhealthy after deploy | A required environment variable is missing, or the knowledge services are unreachable. Check `bizcare-api` logs. |
| Chat stream stalls behind a proxy | Disable proxy buffering for the API route; the reference Caddyfile uses `flush_interval -1`. |

## 12. Files

| File | Purpose |
| --- | --- |
| `README.md` | This build and deployment walkthrough. |
| `PORTAINER_GITOPS.md` | Step-by-step Portainer 2.45 LTS GitOps guide for `refs/heads/staging`. |
| `validate_portainer_gitops.py` | CI and local validator for Portainer GitOps Compose and `.env.example` rules. |
| `compose.yml` | Portainer stack. Prebuilt images only. |
| `Dockerfile.backend` | Backend and mock API image. |
| `Dockerfile.frontend` | Next.js web image. |
| `Dockerfile.demo` | Static demo sites image. |
| `.env.example` | Full stack environment template for Portainer and the local CLI. |
| `backend.prod.env.example` | Backend-only reference values. Not loaded automatically. |
| `compose.host-proxy.yml` | Optional local debug override for the mock API ports. Not used by Portainer. |
| `Caddyfile` | Reference for a separate reverse proxy. Not used by `compose.yml`. |
