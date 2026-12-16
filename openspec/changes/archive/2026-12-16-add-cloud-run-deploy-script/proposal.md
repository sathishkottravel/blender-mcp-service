# Proposal

## Why

Deploying to Cloud Run today means copying nine manual PowerShell steps from the Readme: setting variables, building two images, pushing a hand-picked tag (`:v1`), creating secrets from temporary files and assembling a long `gcloud run deploy` command. It is easy to push an untraceable or reused tag, leak a secret into a plain env var, or drift from the documented service settings. A single repeatable script that reads a `.env` file and deploys a versioned image removes that toil and makes every revision traceable to its source.

## What Changes

- Add a `deploy/cloud-run/` folder with a bash deploy script (`deploy.sh`) that runs in Git Bash, Linux, macOS and CI.
- The script loads and parses a `.env` file (default `deploy/cloud-run/.env`, overridable) for both **deployment settings** (project, region, repository, service name, bucket, resources) and **runtime parameters** for the service.
- **Build decision: build the image locally and push it to Artifact Registry** (rationale in design.md). The script builds the base image (`Dockerfile`) and the Cloud Run image (`Dockerfile.cloudrun`) for `linux/amd64`, then pushes the Cloud Run image.
- Images are tagged with version info: `<chat-agent version>-<git short sha>` (plus `-dirty` when the working tree has uncommitted changes), e.g. `sceneforge-chat-agent:0.1.0-09a3435`. The version is also stored as OCI image labels and an `APP_VERSION` env var on the service.
- Runtime parameters from `.env` are applied to the Cloud Run service so they appear (and can be edited) in the Cloud Run console under **Variables & Secrets**:
  - Secret keys (`ANTHROPIC_API_KEY`, `API_KEYS` by default, configurable) are written as new versions in Secret Manager and referenced with `--set-secrets`.
  - All other runtime keys are set as plain environment variables via an env-vars file.
- Idempotent one-time setup (enable APIs, create the Artifact Registry repo, bucket, secrets and IAM bindings) when the resources are missing.
- A `--dry-run` mode that prints the resolved image name, env vars and gcloud/docker commands (secret values masked) without changing anything; flags to skip build (`--skip-build`, redeploy an existing tag) or skip push.
- Add `deploy/cloud-run/.env.example`, a short `deploy/cloud-run/README.md`, and git-ignore `deploy/cloud-run/.env`. Replace the Readme's manual Cloud Run section with a pointer to the script (keeping the manual steps as reference in the setup guide).

## Capabilities

### New Capabilities
- `cloud-run-deployment`: Scripted, repeatable deployment of the all-in-one container to Cloud Run: `.env` loading and parsing, versioned image naming, local build and push to Artifact Registry, split of runtime parameters into Cloud Run env vars and Secret Manager secrets, and idempotent provisioning of supporting resources.

### Modified Capabilities
<!-- None: no existing specs under openspec/specs/. -->

## Impact

- **New files**: `deploy/cloud-run/deploy.sh`, `deploy/cloud-run/.env.example`, `deploy/cloud-run/README.md`.
- **Modified files**: `.gitignore` (ignore `deploy/cloud-run/.env`), `Readme.md` (Cloud Run section), `docs/blender-mcp-service-setup.md` §8 (link to script), `Dockerfile.cloudrun` (accept version build args and set OCI labels / `APP_VERSION`).
- **No application code changes**: the chat agent, entrypoint and Blender image behave the same; the script only sets the env vars they already read.
- **Tooling dependencies**: bash 4+, `docker` (with buildx for `--platform`), `gcloud` CLI authenticated, `git`.
- **GCP**: uses Cloud Run, Artifact Registry, Secret Manager and Cloud Storage (same as the current manual steps). Each deploy creates new secret versions only when values changed.
