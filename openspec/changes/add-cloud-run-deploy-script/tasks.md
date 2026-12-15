# Tasks

## 1. Scaffolding and configuration template

- [x] 1.1 Create `deploy/cloud-run/deploy.sh` (LF line endings, executable bit via `git update-index --chmod=+x`) with `set -euo pipefail`, a bash 4+ check, repo-root resolution from the script's own path, flag parsing (`--env-file`, `--tag`, `--skip-build`, `--skip-push`, `--dry-run`, `--help`), targeted `MSYS2_ARG_CONV_EXCL='httpGet.path=;volume='` and the `CLOUDSDK_PYTHON` bundled-Python fallback (design Decision 7); verify `bash deploy/cloud-run/deploy.sh --help` from the repo root and from `deploy/cloud-run/` prints usage and exits 0, and an unknown flag exits non-zero
- [x] 1.2 Add `deploy/cloud-run/.env.example` listing every `CLOUDRUN_*` key with its default (design Decision 3) and the runtime keys (`ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `API_KEYS`, `API_KEY_AUTH_ENABLED`, `AGENT_TOOL_CALL_LIMIT`) with placeholders, plus notes on quoting, no inline comments, and the forbidden keys; verify every key the script reads appears in it
- [x] 1.3 Add `deploy/cloud-run/.env` to `.gitignore`; verify `git check-ignore deploy/cloud-run/.env` matches and `.dockerignore`'s `**/.env` already excludes it from build contexts
- [x] 1.4 Add `deploy/cloud-run/tests/` with a test runner `run-tests.sh` that puts stub `docker`, `gcloud` and `git` scripts on `PATH` (stubs log their argv to a file and return canned output), so the script can be tested offline; verify the runner executes an empty test and exits 0

## 2. .env parsing and validation

- [x] 2.1 Implement `parse_env` (design Decision 4): line-by-line read into an associative array, CRLF strip, blank/comment skip, optional `export `, split on first `=`, key-name check, one pair of matching outer quotes stripped, no expansion, error with file and line number on invalid lines, missing-file error pointing to `.env.example`; verify with tests covering CRLF, quotes, `abc=,def`, `$(touch ...)` staying literal (and no file created), a last line without newline, and an invalid line
- [x] 2.2 Implement `resolve_config`: split `CLOUDRUN_*` settings from runtime parameters, apply defaults, require `CLOUDRUN_PROJECT` / `CLOUDRUN_REGION`, split runtime keys into secrets (`CLOUDRUN_SECRET_KEYS`) and plain variables; verify with tests that `CLOUDRUN_*` keys never reach the plain variable set and that missing required keys or empty secret keys fail before any stub `docker`/`gcloud` call is logged
- [x] 2.3 Implement reserved-key validation (`PORT`, `K_*`, `CLOUD_RUN_*`, non-empty `BLENDER_CONTAINER`, `HOST` other than `0.0.0.0`) with an explanatory message; verify with one test per rule

## 3. Versioned image tag and build

- [x] 3.1 Implement `compute_tag`: version from `chat-agent/pyproject.toml` `[project]` section, `git rev-parse --short HEAD`, `-dirty-<UTC YYYYMMDDHHMMSS>` when `git status --porcelain --untracked-files=no` is non-empty, `-nogit-<timestamp>` fallback, `--tag` override, and the sanitized revision label; verify with stub-`git` tests for clean (`0.1.0-09a3435`), dirty, no-git and override cases
- [x] 3.2 Update `Dockerfile.cloudrun` to accept `APP_VERSION` and `GIT_COMMIT` build args, set `org.opencontainers.image.version` / `.revision` labels and `ENV APP_VERSION`; verify `docker build` still works without the args (defaults) and `docker inspect` shows the labels when built with them
- [x] 3.3 Implement `build` and `push`: `docker build --platform linux/amd64 -t blender-mcp-service:<tag> .`, then `docker build --platform linux/amd64 -f Dockerfile.cloudrun --build-arg BASE_IMAGE=blender-mcp-service:<tag> --build-arg APP_VERSION=... --build-arg GIT_COMMIT=... -t <registry image>:<tag> .`, `gcloud auth configure-docker <region>-docker.pkg.dev --quiet`, `docker push`; skip both when a clean tag already exists in the registry; honor `--skip-build` (fail if tag missing) and `--skip-push`; verify with stub tests for each path, checking the logged docker argv
- [x] 3.4 Run a real local build with `--skip-push` from Git Bash on Windows; verify both images build and `docker inspect` of the Cloud Run image shows the version labels

## 4. Cloud resources, secrets and deploy

- [x] 4.1 Implement `ensure_resources` (design Decision 6): enable `run`, `artifactregistry`, `secretmanager`, `storage` APIs; describe-or-create the Artifact Registry repo and bucket; resolve the runtime service account (`CLOUDRUN_SERVICE_ACCOUNT` or `<project number>-compute@developer.gserviceaccount.com`); grant `roles/storage.objectAdmin` on the bucket; verify with stub tests that existing resources produce no create calls and missing ones produce exactly one each
- [x] 4.2 Implement `sync_secrets` (design Decision 5): secret id from prefix + key, create if missing, compare with `versions access latest`, add a version via stdin only when changed, read the latest version number, grant `roles/secretmanager.secretAccessor` to the service account, and build `KEY=<id>:<number>` references; verify with stub tests for first deploy, unchanged and changed values, and that no secret value appears in any logged argv or script output
- [x] 4.3 Implement `deploy`: write the plain variables (plus `APP_VERSION`) to a YAML temp file with single-quote escaping and `EXIT` trap cleanup; run `gcloud run deploy` from a bash array with the image, resources from config, `--cpu-boost`, `--execution-environment gen2`, `--env-vars-file`, `--set-secrets`, `--update-labels version=...`, `--service-account`, the bucket volume at `/output`, the `/health` startup probe and `--allow-unauthenticated` / `--no-allow-unauthenticated`; verify with stub tests that the logged argv matches the spec defaults and that the YAML file round-trips values with commas, quotes and `#`, and is deleted afterwards
- [x] 4.4 Implement `--dry-run` through a `run` wrapper (print, don't execute) and a summary of image, settings, plain variables and masked secrets; verify with a stub test that only read-only gcloud calls (or none) are logged and secret values are masked
- [x] 4.5 Implement `smoke_test`: print service URL (`gcloud run services describe --format='value(status.url)'`) and image, then `curl -fsS <url>/health` with a retry window for the cold start; verify with a stub test and a failing-stub test that a failed step exits non-zero and skips later steps

## 5. Documentation

- [x] 5.1 Write `deploy/cloud-run/README.md`: prerequisites (bash 4+, Docker, gcloud login), quick start (`cp .env.example .env`, `--dry-run`, deploy), the build-locally decision in two sentences, tag format, `.env` as source of truth (console edits get overwritten), secrets handling, redeploy/rollback with `--skip-build --tag`, and Windows Git Bash notes; verify every command in it runs as written in dry-run mode
- [x] 5.2 Replace the manual "Deploy to Cloud Run" steps in `Readme.md` with a short pointer to the script and keep the manual commands in `docs/blender-mcp-service-setup.md` §8 as reference, adding a link to the script there; verify links resolve and no `:v1` manual tag remains in the Readme

## 6. End-to-end verification

- [x] 6.1 Run `bash deploy/cloud-run/tests/run-tests.sh` from Git Bash and from a Linux shell (e.g. WSL or a container); verify all tests pass in both
- [ ] 6.2 Deploy to the real project with a filled-in `.env`: run `--dry-run`, then a full deploy; verify the Cloud Run console shows the plain variables and the secrets (pinned versions) under Variables & Secrets, the revision has the `version` label, `/health` returns 200 and a `/chat` request with an API key writes to the bucket
- [ ] 6.3 Rerun the script without changes; verify it skips build and push, adds no secret versions and only creates a new revision; then redeploy a previous tag with `--skip-build --tag <tag>` to confirm rollback works

## Workflow follow-up

- Delete the old manually created secrets (`anthropic-api-key`, `chat-api-keys`) and the `:v1` image after the scripted deploy is confirmed.
- Archive the change after review with `/opsx:archive`.
