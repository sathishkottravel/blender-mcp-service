# cloud-run-deployment Specification

## Purpose

Provides a single, repeatable command that builds a versioned image of the all-in-one SceneForge container and deploys it to Cloud Run, configured from a `.env` file, with secrets kept in Secret Manager.

## Requirements

### Requirement: Deploy script location and invocation
The repository SHALL provide an executable bash script at `deploy/cloud-run/deploy.sh` that deploys the all-in-one container to Cloud Run. It SHALL run from any working directory, resolve paths relative to the repository root, and support `--help`.

#### Scenario: Run from another directory
- **WHEN** the user runs `bash deploy/cloud-run/deploy.sh` from the repository root or `./deploy.sh` from `deploy/cloud-run/`
- **THEN** the script builds from the repository root's `Dockerfile` and `Dockerfile.cloudrun` in both cases

#### Scenario: Help
- **WHEN** the user runs the script with `--help`
- **THEN** it prints the usage, options and the `.env` keys it reads, and exits 0 without calling docker or gcloud

### Requirement: Load the .env file
The script SHALL read configuration from `deploy/cloud-run/.env` by default, or from the file given with `--env-file <path>`. It SHALL fail with a clear message, before any build or cloud call, if the file is missing.

#### Scenario: Default file
- **WHEN** the script runs without `--env-file` and `deploy/cloud-run/.env` exists
- **THEN** it loads its values

#### Scenario: Custom file
- **WHEN** the script runs with `--env-file ./prod.env`
- **THEN** it loads `./prod.env` instead of the default

#### Scenario: Missing file
- **WHEN** the selected `.env` file does not exist
- **THEN** the script exits non-zero naming the missing path and pointing to `deploy/cloud-run/.env.example`

### Requirement: Parse .env safely
The script SHALL parse `.env` as data, never execute it. It SHALL accept `KEY=VALUE` lines, ignore blank lines and `#` comments, accept an optional `export ` prefix, strip one pair of matching surrounding single or double quotes, strip a trailing CR, and keep everything after the first `=` (including `=`, `,`, `#` and spaces inside quotes) as the value. It SHALL NOT expand variables or command substitutions.

#### Scenario: Windows line endings and quotes
- **WHEN** the file was saved with CRLF and contains `CLAUDE_MODEL="claude-sonnet-5-5"`
- **THEN** `CLAUDE_MODEL` is `claude-sonnet-5-5` with no quote or CR characters

#### Scenario: Value with commas and equals signs
- **WHEN** the file contains `API_KEYS=abc=,def`
- **THEN** `API_KEYS` is `abc=,def`

#### Scenario: No code execution
- **WHEN** the file contains `X=$(touch /tmp/pwned)`
- **THEN** `X` is the literal string `$(touch /tmp/pwned)` and no command runs

#### Scenario: Invalid line
- **WHEN** a non-comment line has no `=` or its key is not a valid environment variable name
- **THEN** the script exits non-zero naming the file and line number

### Requirement: Separate deployment settings from runtime parameters
Keys starting with `CLOUDRUN_` SHALL be deployment settings used only by the script (project, region, repository, service, bucket, resources, secret list). All other keys SHALL be runtime parameters for the service. Required settings: `CLOUDRUN_PROJECT` and `CLOUDRUN_REGION`; all others SHALL have documented defaults matching the recommended Cloud Run configuration.

#### Scenario: Deployment settings are not sent to the service
- **WHEN** the `.env` contains `CLOUDRUN_REGION=europe-west1` and `CLAUDE_MODEL=claude-sonnet-5-5`
- **THEN** the service gets `CLAUDE_MODEL` and no `CLOUDRUN_REGION` variable

#### Scenario: Missing required setting
- **WHEN** `CLOUDRUN_PROJECT` is not set
- **THEN** the script exits non-zero before building, naming the missing key

#### Scenario: Defaults
- **WHEN** only the required settings are given
- **THEN** the service is deployed as `sceneforge-blender` with 2 CPU, 4Gi memory, CPU boost, concurrency 1, min instances 0, max instances 1, timeout 900 s, second-generation execution environment and a `/health` startup probe

### Requirement: Reject reserved runtime keys
The script SHALL refuse runtime parameters that Cloud Run reserves or that would break the container's direct mode: `PORT` and any key starting with `K_` or `CLOUD_RUN_` SHALL be errors. A non-empty `BLENDER_CONTAINER`, or a `HOST` other than `0.0.0.0`, SHALL be errors.

#### Scenario: Reserved key
- **WHEN** the `.env` contains `PORT=8000`
- **THEN** the script exits non-zero explaining that Cloud Run sets `PORT`

#### Scenario: Host-only setting copied from chat-agent/.env
- **WHEN** the `.env` contains `BLENDER_CONTAINER=blender-mcp-service`
- **THEN** the script exits non-zero explaining that the Cloud Run image runs the MCP server in direct mode

### Requirement: Versioned image name
The image SHALL be named `<region>-docker.pkg.dev/<project>/<repository>/sceneforge-chat-agent:<version>`, where `<version>` is `<chat-agent version>-<git short commit>`, the chat-agent version taken from `chat-agent/pyproject.toml`. With uncommitted changes the tag SHALL get a `-dirty-<UTC timestamp>` suffix. `--tag <tag>` SHALL override the computed tag.

#### Scenario: Clean working tree
- **WHEN** `chat-agent/pyproject.toml` has `version = "0.1.0"`, HEAD is `09a3435` and the working tree is clean
- **THEN** the tag is `0.1.0-09a3435`

#### Scenario: Uncommitted changes
- **WHEN** the working tree has uncommitted changes to tracked files
- **THEN** the tag is `0.1.0-09a3435-dirty-<YYYYMMDDHHMMSS>` and the script prints a warning

#### Scenario: Version recorded in the image and the service
- **WHEN** an image is built and deployed
- **THEN** the image carries OCI labels for the version and git commit, the service gets an `APP_VERSION` runtime variable with the tag, and the revision gets a `version` label (sanitized for Cloud Run label rules)

### Requirement: Build locally and push to Artifact Registry
By default the script SHALL build the base image from `Dockerfile` and the Cloud Run image from `Dockerfile.cloudrun` locally for `linux/amd64`, using the freshly built base image, and push the Cloud Run image to Artifact Registry. `--skip-build` SHALL deploy an already pushed tag without building; `--skip-push` SHALL build only.

#### Scenario: Default build and push
- **WHEN** the script runs without build flags
- **THEN** both images are built for `linux/amd64`, and the versioned Cloud Run image is pushed before deploying

#### Scenario: Tag already in the registry
- **WHEN** the computed clean tag already exists in Artifact Registry
- **THEN** the script skips build and push and deploys that existing image

#### Scenario: Redeploy without building
- **WHEN** the script runs with `--skip-build --tag 0.1.0-09a3435` and that tag exists in the registry
- **THEN** it deploys it without calling `docker build`

#### Scenario: Skip-build with a missing tag
- **WHEN** the script runs with `--skip-build` and the tag is not in the registry
- **THEN** it exits non-zero before deploying

### Requirement: Runtime parameters appear as Cloud Run variables
Runtime parameters that are not secrets SHALL be set as plain environment variables on the service, visible and editable under Variables & Secrets in the Cloud Run console. The `.env` SHALL be the source of truth: each deploy SHALL replace the service's plain variables with exactly the `.env` runtime parameters plus `APP_VERSION`. Values containing commas SHALL be preserved.

#### Scenario: Plain variables set
- **WHEN** the `.env` contains `CLAUDE_MODEL=claude-sonnet-5-5` and `AGENT_TOOL_CALL_LIMIT=20`
- **THEN** the deployed revision has both as plain environment variables with those values

#### Scenario: Removed key
- **WHEN** a runtime key was deployed before and is removed from `.env`
- **THEN** the next deploy removes it from the service

### Requirement: Secret runtime parameters go to Secret Manager
Keys listed in `CLOUDRUN_SECRET_KEYS` (default `ANTHROPIC_API_KEY,API_KEYS`) SHALL be stored in Secret Manager and referenced by the service as secret environment variables, never as plain ones. Each secret SHALL get a new version only when its value changed, and the service SHALL reference that exact version number, not `latest`. Secret values SHALL NOT appear on command lines, in logs or in dry-run output.

#### Scenario: First deploy
- **WHEN** the secret for `ANTHROPIC_API_KEY` does not exist
- **THEN** the script creates it, adds the value as version 1 and deploys with `ANTHROPIC_API_KEY` referencing version 1

#### Scenario: Unchanged value
- **WHEN** the value in `.env` equals the secret's latest version
- **THEN** no new version is added and the service references the existing latest version number

#### Scenario: Changed value
- **WHEN** the value in `.env` differs from the secret's latest version
- **THEN** a new version is added and the service references the new version number

#### Scenario: Empty secret
- **WHEN** a key in `CLOUDRUN_SECRET_KEYS` is missing or empty in `.env`
- **THEN** the script exits non-zero before building, naming the key

### Requirement: Provision missing supporting resources
Before deploying, the script SHALL ensure the required Google APIs are enabled and the Artifact Registry repository, output Cloud Storage bucket and secrets exist, creating only what is missing. It SHALL grant the service's runtime service account access to the secrets and the bucket. Re-running it SHALL be safe.

#### Scenario: New project
- **WHEN** the project has none of the resources
- **THEN** the script creates the repository, bucket and secrets, grants access, and deploys

#### Scenario: Existing resources
- **WHEN** all resources already exist
- **THEN** the script creates nothing new except changed secret versions and a new service revision

### Requirement: Dry run
With `--dry-run` the script SHALL validate the `.env`, print the image name, deployment settings, plain runtime variables, secret keys (values masked) and the docker and gcloud commands it would run, and SHALL NOT build, push or change any cloud resource.

#### Scenario: Dry run output
- **WHEN** the script runs with `--dry-run`
- **THEN** it prints the planned image tag and commands, shows `ANTHROPIC_API_KEY` as masked, and makes no changes

### Requirement: Deploy result
After a successful deploy the script SHALL print the service URL and deployed image, and call `/health` on the service. A failed command SHALL stop the script with a non-zero exit code.

#### Scenario: Success
- **WHEN** the deploy succeeds
- **THEN** the script prints the URL, the image tag and the `/health` result

#### Scenario: Failure
- **WHEN** `docker push` or `gcloud run deploy` fails
- **THEN** the script stops with a non-zero exit code and does not run later steps

### Requirement: Local .env stays out of git and images
`deploy/cloud-run/.env` SHALL be git-ignored and excluded from Docker build contexts, and the repository SHALL provide `deploy/cloud-run/.env.example` documenting every key with placeholder values.

#### Scenario: Ignored file
- **WHEN** the user creates `deploy/cloud-run/.env`
- **THEN** `git status` does not list it and it is not copied into any image
