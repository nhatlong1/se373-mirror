# Portainer 2.45 LTS GitOps Deployment Guide (`main`)

This guide walks through deploying `nhatlong1/se373-mirror` with **Portainer 2.45 LTS** using **GitOps (Repository stack)** tracking the `main` deployment branch (`refs/heads/main`). Development happens on `staging`, and opening a PR from `staging` to `main` triggers Docker verification and Portainer GitOps validation before merging to `main` for release and deployment.

## 1. Prerequisites

- **Portainer 2.45 LTS** managing a **Docker Standalone** environment (for example, `oracle-vps-arm-1.li-pomano.ts.net` running `linux/arm64`).
  - Do **not** deploy `deploy/compose.yml` to Docker Swarm: it uses `container_name`, `depends_on` health conditions, and `restart: unless-stopped`.
- **Prebuilt container images** published to GHCR under `ghcr.io/nhatlong1/se373-mirror`:
  - `ghcr.io/nhatlong1/se373-mirror/api:<tag>` (used by `api`, `mock-moc`, `mock-gym`)
  - `ghcr.io/nhatlong1/se373-mirror/web:<tag>`
  - `ghcr.io/nhatlong1/se373-mirror/demo:<tag>`
  - `deploy/compose.yml` intentionally contains **no `build:`**, **no `env_file:`**, and **no host/relative bind mounts**, and requires an explicit `BIZCARE_IMAGE_TAG` (no implicit `latest` fallback).
- **External infrastructure** reachable from the Docker host: Qdrant, SeaweedFS (S3), embedding service, and LLM provider (OpenAI or Google).

## 2. Configure GHCR Registry Authentication (if packages are private)

New GHCR packages are private by default. Either make `api`, `web`, and `demo` packages public in GitHub (**Package settings > Change visibility**), or register GHCR in Portainer 2.45 LTS:

1. In Portainer, open **Registries > Add registry**.
2. Select **Custom registry**.
3. Fill in:
   - **Name:** `ghcr-se373`
   - **Registry URL:** `ghcr.io`
   - **Authentication:** enabled
   - **Username:** your GitHub username
   - **Password:** a GitHub Personal Access Token (classic `read:packages`, or fine-grained token with `Packages: Read-only`)
4. Click **Add registry**.

Portainer uses this saved registry automatically when pulling images from `ghcr.io/nhatlong1/se373-mirror/*`.

## 3. Create the GitOps Stack in Portainer 2.45 LTS

1. Select your **Docker Standalone** environment in Portainer.
2. Open **Stacks > Add stack**.
3. **Name:** `bizcare-app`
4. **Build method:** choose **Repository**.
5. **Repository configuration:**

   | Field | Value |
   | --- | --- |
   | **Authentication** | Off for a public repo. For a private repo, enable it and use your GitHub username + a fine-grained PAT with `Contents: Read-only`. |
   | **Repository URL** | `https://github.com/nhatlong1/se373-mirror` |
   | **Repository reference** | `refs/heads/main` |
   | **Compose path** | `deploy/compose.yml` |
   | **Additional paths** | *(leave empty — `deploy/compose.host-proxy.yml` is for local CLI debugging only)* |
   | **Skip TLS verification** | Unchecked |

6. **Automatic updates (GitOps):**
   Enable **Automatic updates**, then pick one mechanism:

   - **Polling (recommended for Tailscale-private hosts like `oracle-vps-arm-1.li-pomano.ts.net`):**
     - **Mechanism:** `Polling`
     - **Fetch interval:** `5m` (or your preferred cadence)
     - Works out of the box without exposing Portainer to the public internet.
   - **Webhook (only if Portainer's URL is reachable from GitHub):**
     - **Mechanism:** `Webhook`
     - Copy the generated Portainer webhook URL after stack creation.
     - In GitHub, open **Settings > Webhooks > Add webhook**, paste the URL, set content type to `application/json`, and subscribe to **Just the push event** (or invoke it from CI after publishing new images).

   Recommended GitOps toggles in Portainer 2.45 LTS:
   - **Re-pull image and redeploy:** **Enabled** — ensures Portainer pulls updated images whenever a GitOps update runs.
   - **Force redeployment:** **Enabled** if you want Portainer to revert manual host-side container edits back to the Git state on `refs/heads/main`.

7. **Environment variables:**
   - Copy `deploy/.env.example` locally, fill in your secrets and target `BIZCARE_IMAGE_TAG` (for example `sha-abc1234`), and click **Load variables from .env file** in Portainer (or switch to **Advanced mode** and paste the `KEY=VALUE` lines).
   - Required variables (the stack fails fast if any of these are missing):
     - `BIZCARE_IMAGE_TAG` (immutable tag, e.g. `sha-<short-sha>` or semver `1.0.0`)
     - `QDRANT_URL`, `QDRANT_API_KEY`
     - `FS_S3_ENDPOINT`, `SEAWEEDFS_ACCESS_KEY`, `SEAWEEDFS_SECRET_KEY`
     - `EMBEDDING_ENDPOINT`, `EMBEDDING_MODEL`
     - `MODEL_ID` (plus `OPENAI_API_KEY` and `OPENAI_BASE_URL` when `MODEL_PROVIDER=openai`)
   - Tailscale host defaults already set in `deploy/.env.example`:
     - `BIZCARE_IMAGE_REGISTRY=ghcr.io/nhatlong1/se373-mirror`
     - `APP_CORS_ORIGINS=https://oracle-vps-arm-1.li-pomano.ts.net:3000,https://oracle-vps-arm-1.li-pomano.ts.net:8080`
     - `PUBLIC_BASE_URL=https://oracle-vps-arm-1.li-pomano.ts.net:8000`
   - Reminder: `NEXT_PUBLIC_*` and `DEMO_WIDGET_BASE_URL` are baked into the `web` and `demo` images at build time, not read from Portainer runtime environment variables.

8. Click **Deploy the stack**.

> **First startup note:** `bizcare-api` runs knowledge reconciliation on startup and has a `180s` healthcheck `start_period`. Portainer may show `starting` for 1–3 minutes before transitioning to `healthy`.

## 4. Day-2 Operations (Updates, Rollbacks, and Persistence)

### Updating to a new image release
1. Open a pull request from `staging` to `main` so `.github/workflows/docker-release.yml` verifies all three `linux/arm64` Docker images and `.github/workflows/ci.yml` validates the Portainer GitOps stack, then merge to `main` (or push a `v*` tag / run `workflow_dispatch` after switching **Use workflow from** from `staging` to `main` or a `v*` tag — non-release branches are blocked unless `allow_non_main_publish` is explicitly enabled) to publish the new image set to GHCR (or build via local `docker buildx`).
2. (Recommended) Verify SLSA build provenance before deploying:
   ```bash
   for image in api web demo; do
     gh attestation verify "oci://ghcr.io/nhatlong1/se373-mirror/$image:sha-<short-sha>" \
       --repo nhatlong1/se373-mirror
   done
   ```
3. In Portainer, open **Stacks > bizcare-app > Editor**, update `BIZCARE_IMAGE_TAG` to the new tag, ensure **Re-pull image and redeploy** is checked, and click **Update the stack**.
4. Any changes merged to `deploy/compose.yml` on `refs/heads/main` are picked up automatically on the next GitOps poll or webhook trigger.

### Rolling back
- **Image rollback:** set `BIZCARE_IMAGE_TAG` back to the previous known-good `sha-<short-sha>` tag in Portainer and click **Update the stack**.
- **Compose rollback:** revert the commit on `main` (`git revert <sha> && git push origin main`) and let Portainer GitOps reconcile (or click **Pull and redeploy** in the stack view).

### Persistent data across GitOps redeploys
All persistent state lives in four Docker named volumes declared in `deploy/compose.yml`:
- `bizcare-data` (`/app/data` — SQLite databases, checkpoints, audit logs)
- `bizcare-workspaces` (`/app/mock_apis/data`)
- `bizcare-traces` (`/app/traces`)
- `bizcare-mock-state` (`/app/mock_apis/.state`)

GitOps redeploys recreate containers while keeping these named volumes intact. Keep `PENDING_ACTION_KEY` unchanged across redeploys so sealed Meta tokens and pending actions remain readable.

#### One-time volume ownership migration (upgrading existing root-owned volumes)
The hardened backend image (`api`, `mock-moc`, `mock-gym`) runs as non-root `appuser` (`10001:10001`) with `cap_drop: [ALL]` and `no-new-privileges:true`. Fresh deployments automatically initialize the four named volumes with `10001:10001` ownership.

If you are upgrading an **existing** stack whose named volumes were created when the containers ran as `root`, run this one-time ownership migration on the Docker host **after stopping the stack and before starting the hardened release**:

```bash
# Replace `bizcare-app_` if your Portainer stack uses a different project prefix
# (check with `docker volume ls`).
for vol in bizcare-data bizcare-workspaces bizcare-traces bizcare-mock-state; do
  docker run --rm \
    -v "bizcare-app_${vol}:/target" \
    alpine:3.21 \
    chown -R 10001:10001 /target
done
```

## 5. Validate Locally Before Merging to `main`

CI runs this check automatically on pull requests targeting `main` (such as `staging` → `main`) and pushes to `main`, and you can run it locally before opening a release PR:

```bash
python3 deploy/validate_portainer_gitops.py --require-docker
```

To inspect the rendered Compose config with your local `.env`:

```bash
BIZCARE_IMAGE_TAG=sha-abc1234 \
  docker compose --env-file deploy/.env.example -f deploy/compose.yml config
```

## 6. Troubleshooting Portainer 2.45 LTS GitOps

| Symptom | Cause & Fix |
| --- | --- |
| `reference not found` or git clone error | Verify **Repository reference** is `refs/heads/main` (not `main` alone) and, if the repo is private, check that repository **Authentication** uses a PAT with `Contents: Read-only`. |
| `set BIZCARE_IMAGE_TAG to an immutable release tag` | `BIZCARE_IMAGE_TAG` is blank or unset in the stack environment variables. Set it to a published `sha-<short-sha>` or semver tag. |
| `pull access denied` / `unauthorized` on `ghcr.io` | Add `ghcr.io` under Portainer **Registries** with a `read:packages` token, or make the GHCR packages public. |
| `manifest unknown` | The `BIZCARE_IMAGE_TAG` does not exist in `BIZCARE_IMAGE_REGISTRY`, or the workflow has not finished pushing images. |
| `exec format error` | Host architecture does not match the image. `oracle-vps-arm-1.li-pomano.ts.net` requires `linux/arm64` images. |
| Webhook does not trigger on Tailscale-only host | GitHub cannot reach private Tailscale endpoints. Switch GitOps **Automatic updates** to **Polling** (e.g., `5m`). |
| `bizcare-api` shows `starting` / `unhealthy` | First-boot knowledge reconciliation can take up to 3 minutes, or a required external service (`QDRANT_URL`, `FS_S3_ENDPOINT`, `EMBEDDING_ENDPOINT`) is unreachable. Inspect `bizcare-api` container logs. |
