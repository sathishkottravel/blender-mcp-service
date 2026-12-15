# Deploy to Cloud Run

`deploy.sh` builds the all-in-one container (Blender + Blender Lab MCP + chat agent), pushes it to Artifact Registry with a versioned tag and deploys it to Cloud Run. Everything it needs comes from one `.env` file.

## Prerequisites

- bash 4.4 or newer: Git Bash on Windows, Linux, or Homebrew bash on macOS
- Docker with 4 GB of memory or more (the image is built locally)
- The [gcloud CLI](https://cloud.google.com/sdk/docs/install), logged in with `gcloud auth login`, with permission to manage Cloud Run, Artifact Registry, Secret Manager, Cloud Storage and IAM in the project
- `git` and `curl`

## Quick start

From the repository root:

```bash
cp deploy/cloud-run/.env.example deploy/cloud-run/.env
# Edit deploy/cloud-run/.env: CLOUDRUN_PROJECT, CLOUDRUN_REGION, ANTHROPIC_API_KEY, API_KEYS

bash deploy/cloud-run/deploy.sh --dry-run   # validate and show what would run
bash deploy/cloud-run/deploy.sh             # build, push and deploy
```

The script then:

1. Validates `.env`.
2. Enables the APIs and creates the image repository and the output bucket if they are missing.
3. Builds both images for `linux/amd64` and pushes the Cloud Run image.
4. Stores the secrets in Secret Manager.
5. Deploys, prints the service URL and waits for `/health`.

The first request after the service has been idle takes about 30 s (cold start).

## Options

| Option | Effect |
|---|---|
| `--env-file <path>` | Use another file, e.g. `deploy/cloud-run/prod.env` (default `deploy/cloud-run/.env`) |
| `--tag <tag>` | Use this image tag instead of the computed one |
| `--skip-build` | Deploy a tag that is already in Artifact Registry |
| `--skip-push` | Build the images locally only, so you can test them with `docker run` |
| `--dry-run` | Print the image, settings, variables (secrets masked) and commands; make no docker or gcloud calls |

## Why the image is built locally

The image is built on your machine and pushed, not built with Cloud Build. The Blender base image is several GB and rarely changes, and Docker's local layer cache rebuilds only what changed, usually just the chat-agent layers. It also means the image you tested locally with `docker run` is the exact one that gets deployed. Only the first push uploads the large Blender layers.

## Image tags

```
<region>-docker.pkg.dev/<project>/<repository>/sceneforge-chat-agent:<version>-<commit>
e.g.  europe-west1-docker.pkg.dev/my-project/sceneforge/sceneforge-chat-agent:0.1.0-a95c9f0
```

- `<version>` comes from `chat-agent/pyproject.toml` and `<commit>` is the short git commit.
- With uncommitted changes, the tag gets `-dirty-<UTC timestamp>` added and the script prints a warning. Commit first to get a reusable tag.
- If the tag is already in Artifact Registry, build and push are skipped.
- The tag is also stored:
  - in the image labels `org.opencontainers.image.version` and `.revision`
  - in the service's `APP_VERSION` variable
  - in the `version` label on the Cloud Run service (with dots replaced by dashes)

## Variables and secrets

- Keys starting with `CLOUDRUN_` configure the script and are never sent to the service. See `.env.example` for all keys and their defaults.
- All other keys are runtime parameters. They appear in the Cloud Run console under **Edit & deploy new revision → Variables & Secrets**:
  - Keys listed in `CLOUDRUN_SECRET_KEYS` (default `ANTHROPIC_API_KEY,API_KEYS`) are stored in Secret Manager as `<service>-<key>`, e.g. `sceneforge-blender-anthropic-api-key`.
    - A new secret version is added only when the value changed.
    - The service is pinned to that exact version number.
    - Secret values never appear in command lines, logs or the dry-run output.
  - The other keys become plain environment variables.
- **The `.env` file is the source of truth.** Each deploy replaces the service's variables and secret references with exactly what `.env` contains. A variable you add or change in the console is lost on the next deploy, so change `.env` instead.
- The script refuses these keys:
  - `PORT`, `K_*` and `CLOUD_RUN_*`, which Cloud Run sets
  - `APP_VERSION`, which the script sets
  - a non-empty `BLENDER_CONTAINER` or a `HOST` other than `0.0.0.0`

  `chat-agent/.env` is for running the agent on the host, so don't copy it unchanged.

## Redeploy and roll back

```bash
# Redeploy or roll back to an image that is already in Artifact Registry
bash deploy/cloud-run/deploy.sh --skip-build --tag 0.1.0-a95c9f0

# List the pushed tags
gcloud artifacts docker images list europe-west1-docker.pkg.dev/<project>/sceneforge/sceneforge-chat-agent --include-tags
```

To move traffic back without a new deploy, use the Cloud Run console (**Revisions → Manage traffic**) or `gcloud run services update-traffic`.

## Windows (Git Bash)

The script handles two Git Bash problems:

- **Path rewriting:** Git Bash rewrites arguments that look like POSIX paths (`mount-path=/output`, `httpGet.path=/health`) before passing them to Windows programs. The script excludes only those arguments with `MSYS2_ARG_CONV_EXCL`. Don't set `MSYS_NO_PATHCONV=1` yourself: it breaks gcloud's own wrapper.
- **gcloud's Python:** in Git Bash, gcloud picks the Microsoft Store `python3` placeholder and fails with "Python was not found". When `CLOUDSDK_PYTHON` is not set, the script points it at the Python bundled with the Cloud SDK.

## Tests

The offline tests use fake `docker`, `gcloud`, `git` and `curl` commands, so they touch neither Docker nor Google Cloud:

```bash
bash deploy/cloud-run/tests/run-tests.sh          # all tests
bash deploy/cloud-run/tests/run-tests.sh secret   # tests whose name contains "secret"
```
