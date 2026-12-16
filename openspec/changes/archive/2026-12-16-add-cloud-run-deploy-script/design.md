# Design

## Context

- Two images exist: `Dockerfile` (Ubuntu + Xvfb + Blender 5.3.1 + Blender Lab MCP, several GB) and `Dockerfile.cloudrun` (`FROM ${BASE_IMAGE}`, default `blender-mcp-service`, adds uv/Python 3.13 and the chat agent). The Cloud Run image only works if the base image is built first.
- The chat agent reads `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `API_KEYS`, `API_KEY_AUTH_ENABLED`, `AGENT_TOOL_CALL_LIMIT`, `BLENDER_*` and `HOST`/`PORT` from the environment. `Dockerfile.cloudrun` bakes in `BLENDER_CONTAINER=""`, `HOST=0.0.0.0`, `PORT=8080`.
- `chat-agent/.env` is for running the agent on the host (it sets `BLENDER_CONTAINER=blender-mcp-service`, `PORT=8000`), so it cannot be reused unchanged for Cloud Run.
- `.dockerignore` already excludes `**/.env`; `.gitignore` only ignores the root `.env`.
- The current Readme deploys by hand with tag `:v1`, secrets `anthropic-api-key` / `chat-api-keys` referenced as `:latest`, and the default compute service account.
- The developer works on Windows with Git Bash, Rancher Desktop (amd64) and the gcloud CLI. Requirements are in `specs/cloud-run-deployment/spec.md`.

## Goals / Non-Goals

**Goals:**
- One bash script, no extra tools beyond `bash`, `git`, `docker`, `gcloud` (no `jq`, `yq` or Python required).
- Works the same in Git Bash on Windows, Linux, macOS and a CI runner.
- Every revision traceable to a commit; secrets never in plain env vars, logs or argv.

**Non-Goals:**
- CI/CD pipeline or Cloud Build trigger (possible follow-up; see Decision 1).
- Pushing the base image to the registry, multi-environment promotion, custom domains, IAM-authenticated invocation, Terraform.
- Changing application code, the entrypoint or the image contents (beyond version labels).

## Decisions

### 1. Build locally and push to Artifact Registry (not Cloud Build)

| | Local build + push (chosen) | Cloud Build (`gcloud builds submit`) |
|---|---|---|
| Base image | Reuses the local Docker layer cache; Blender rebuilds only when `Dockerfile` changes | Every build starts cold unless the base image is pushed and used as `--cache-from`; Blender download and install each time (~5–10 min) |
| Two-stage `FROM` | Works as-is with `BASE_IMAGE=blender-mcp-service:<tag>` | Needs a `cloudbuild.yaml` with two steps, or pushing the base image too |
| Test before deploy | The exact image can be run locally (`docker run`, Readme steps) before it is pushed | Image exists only in the registry |
| Setup | Docker (already required for local work) | Cloud Build API, its service account IAM, a staging bucket; build context upload each time |
| Upload | First push uploads the large Blender layers once; later pushes only the small chat-agent layers | Context upload (small) every build |
| Cost | Free | Build minutes on an `E2_HIGHCPU_8`-class machine for Blender builds |

The image is built once on the developer machine, where the cache already is, and the image that was tested locally is the one that gets deployed. Cloud Build only pays off for CI without a developer machine. The script keeps build and deploy as separate steps (`--skip-build`), so a Cloud Build step can be added later without changing the deploy step.

Builds use `--platform linux/amd64`, because Cloud Run runs AMD64 and this also avoids wrong-architecture images when the script runs on Apple Silicon (slow under emulation there, but correct).

### 2. Version tag `<pyproject version>-<git short sha>[-dirty-<UTC timestamp>]`

- Semantic version from `chat-agent/pyproject.toml` (read with `sed`/`grep` on the `[project]` `version = "..."` line) tells people what release it is; the commit makes it exact and unique per commit.
- `-dirty-<timestamp>` keeps uncommitted builds from overwriting a clean tag or each other, and makes them obvious in the registry.
- Clean tags are immutable by convention: if `gcloud artifacts docker images describe <image>:<tag>` finds the tag, build and push are skipped. This makes re-running the script after a failed deploy fast.
- Considered: `latest` (not traceable, Cloud Run caches by digest anyway), timestamp only (not linked to source), git tags only (no tags exist in the repo yet).
- The version also goes into `--build-arg APP_VERSION/GIT_COMMIT` → OCI labels (`org.opencontainers.image.version`, `.revision`) and `ENV APP_VERSION` in `Dockerfile.cloudrun`; the script also sets `APP_VERSION` as a runtime variable and the revision label `version=<tag with dots as dashes>` (Cloud Run labels allow only lowercase letters, digits, `_` and `-`).
- The base image is tagged locally as `blender-mcp-service:<tag>` and passed as `BASE_IMAGE`, so the Cloud Run image always builds on the base from the same run.

### 3. One `.env` file, `CLOUDRUN_` prefix for deployment settings

A single `deploy/cloud-run/.env` holds both kinds of values, so there is one file per environment (`--env-file prod.env`). The prefix is a simple, visible rule: `CLOUDRUN_*` keys configure the script, everything else goes to the service. Keys:

| Key | Default |
|---|---|
| `CLOUDRUN_PROJECT` | required |
| `CLOUDRUN_REGION` | required |
| `CLOUDRUN_REPOSITORY` | `sceneforge` |
| `CLOUDRUN_SERVICE` | `sceneforge-blender` |
| `CLOUDRUN_IMAGE_NAME` | `sceneforge-chat-agent` |
| `CLOUDRUN_BUCKET` | `<project>-sceneforge-output` |
| `CLOUDRUN_SERVICE_ACCOUNT` | project's default compute service account |
| `CLOUDRUN_SECRET_KEYS` | `ANTHROPIC_API_KEY,API_KEYS` |
| `CLOUDRUN_SECRET_PREFIX` | `<service>-` (secret id = prefix + key in lowercase with `_`→`-`) |
| `CLOUDRUN_CPU` / `CLOUDRUN_MEMORY` | `2` / `4Gi` |
| `CLOUDRUN_MIN_INSTANCES` / `CLOUDRUN_MAX_INSTANCES` / `CLOUDRUN_CONCURRENCY` | `0` / `1` / `1` |
| `CLOUDRUN_TIMEOUT` | `900` |
| `CLOUDRUN_ALLOW_UNAUTHENTICATED` | `true` (the app checks `X-API-Key`) |
| `CLOUDRUN_HEALTH_TIMEOUT` | `300` seconds of `/health` retries after deploy |

Considered: two files (`deploy.env` + `service.env`) — cleaner split, but two files to keep in sync per environment.

Secret ids are derived from the key and prefixed with the service name (`sceneforge-blender-anthropic-api-key`) to avoid clashes with other services in the project. The secrets created by the earlier manual steps (`anthropic-api-key`, `chat-api-keys`) are not reused; they can be deleted after the first scripted deploy (Migration Plan).

### 4. Parse `.env` with a bash loop, never `source`

`source` would run any command in the file and expand `$` in API keys. The parser reads line by line (`IFS= read -r`, handling a last line without newline), strips `\r`, skips blank/`#` lines, removes an optional `export `, splits on the first `=`, validates the key with `^[A-Za-z_][A-Za-z0-9_]*$`, and strips one pair of matching outer quotes. Values go into an associative array (bash 4+; Git Bash ships bash 5), not into the script's own environment, so `.env` keys cannot change the script's behavior (e.g. a `PATH` key). Inline `# comments` after unquoted values are not stripped — documented in `.env.example` — because API keys may contain `#`.

### 5. Plain variables through `--env-vars-file`, secrets through `--set-secrets` with pinned versions

- `--set-env-vars` splits on commas, which breaks values like `API_KEYS`-style lists; `--env-vars-file` takes a YAML map. The script writes one to a temp file, each value single-quoted with `'` doubled, and removes it in an `EXIT` trap. `--env-vars-file` replaces all plain variables, which gives the "`.env` is the source of truth" behavior in the spec. Console edits are then overwritten by the next deploy; the README says to change `.env` instead.
- Secrets: `gcloud secrets versions access latest` is compared with the `.env` value in memory; when different (or missing), `printf '%s' "$value" | gcloud secrets versions add <id> --data-file=-` adds a version without a trailing newline and without putting the value in argv. The script then reads the latest version number (`gcloud secrets versions describe latest --format='value(name.basename())'`, which resolves the `latest` alias to the number it was just compared against) and deploys with `KEY=<id>:<number>`. Pinning means a revision always runs with the secret it was deployed with, and rotating a secret is an explicit redeploy (Cloud Run reads `latest` only at instance start, which would make running instances inconsistent).
- `--set-secrets` replaces all secret references, consistent with the plain variables.

### 6. Provisioning: describe, then create if missing

Each resource is checked with a `describe` call (output discarded) and created only on failure: `gcloud services enable` (idempotent, run once), Artifact Registry repo, bucket (`gcloud storage buckets describe`), secrets. IAM grants use `add-iam-policy-binding`, which is idempotent. `gcloud auth configure-docker <region>-docker.pkg.dev --quiet` runs before the push. Project number for the default service account comes from `gcloud projects describe --format='value(projectNumber)'`.

### 7. Deploy command

Same settings as the Readme's step 8, built as a bash array (no `eval`), plus `--env-vars-file`, `--set-secrets` (or `--clear-secrets` when there are none), `--update-labels version=...` (keeps labels added elsewhere) and `--service-account`. On Windows Git Bash, MSYS rewrites arguments that look like POSIX paths (`mount-path=/output` → `mount-path=C:/Program Files/Git/output`, same for `httpGet.path=/health`) for native programs. Turning conversion off entirely (`MSYS_NO_PATHCONV=1` or `MSYS2_ARG_CONV_EXCL='*'`) breaks gcloud, because its own bash wrapper passes POSIX paths to `python.exe`. So the script excludes only the two affected argument prefixes, `MSYS2_ARG_CONV_EXCL='httpGet.path=;volume='`; its temp file path (`/tmp/...`) is still converted automatically. In Git Bash, gcloud's wrapper also picks the Microsoft Store `python3` stub. When `CLOUDSDK_PYTHON` is unset and the SDK ships `platform/bundledpython/python.exe`, the script sets `CLOUDSDK_PYTHON` to it (no effect on Linux/macOS). All gcloud calls get `--project` and `--quiet` explicitly rather than relying on `gcloud config` (the local default project and region differ from the deploy target).

### 8. Script structure

`set -euo pipefail`; small functions (`parse_env`, `resolve_config`, `validate`, `compute_tag`, `build`, `push`, `ensure_resources`, `sync_secrets`, `deploy`, `smoke_test`); a `run` wrapper that prints each command and, in `--dry-run`, only prints it. Secret values are never passed to `run`, so they cannot be echoed. Flags: `--env-file`, `--tag`, `--skip-build`, `--skip-push`, `--dry-run`, `--help`.

## Risks / Trade-offs

- [First push uploads several GB of Blender layers from the developer's connection] → One-time cost; later pushes upload only changed layers. Documented in the README.
- [`--env-vars-file` / `--set-secrets` overwrite variables added in the console] → The spec makes `.env` the source of truth; README states it. Dry run shows exactly what will be set.
- [Reading the latest secret value to compare it brings the secret into script memory] → It stays in a shell variable, never in argv, files or logs; the user already has it in `.env`.
- [Dirty-tree images accumulate in the registry] → Warning on dirty builds; cleanup policies on the repository are a possible follow-up.
- [`git` not available or not a repo (e.g. source tarball)] → Fall back to tag `<version>-nogit-<timestamp>` with a warning; `--tag` always works.
- [bash 3.2 on stock macOS has no associative arrays] → Script checks `BASH_VERSINFO` and asks for bash 4+ (Homebrew bash).
- [MSYS path conversion corrupts gcloud flags on Windows] → Excluded for the affected argument prefixes only (Decision 7); covered by a manual test from Git Bash.
- [Dry run cannot know which resources exist without calling gcloud] → Dry run makes no gcloud or docker calls at all (works offline, no auth); it prints the create commands marked "if missing" and placeholder secret versions.
- [A long cold start makes `/health` fail right after deploy] → Retries for `CLOUDRUN_HEALTH_TIMEOUT` seconds (default 300).

## Migration Plan

1. Copy `deploy/cloud-run/.env.example` to `deploy/cloud-run/.env` and fill it in (can be based on the root `.env`, minus `PORT`/`HOST`/`BLENDER_CONTAINER`).
2. Run `./deploy/cloud-run/deploy.sh --dry-run`, then without it. The existing service `sceneforge-blender` is updated in place with a new revision; the old `:v1` image and secrets keep working until then.
3. Rollback: `./deploy/cloud-run/deploy.sh --skip-build --tag <previous tag>`, or route traffic to the previous revision in the Cloud Run console (`gcloud run services update-traffic`).
4. After a successful scripted deploy, the old `anthropic-api-key` / `chat-api-keys` secrets can be deleted.
