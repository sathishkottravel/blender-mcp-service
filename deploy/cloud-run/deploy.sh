#!/usr/bin/env bash
# Builds a versioned image of the all-in-one SceneForge container (Blender +
# Blender Lab MCP + chat agent), pushes it to Artifact Registry and deploys it
# to Cloud Run, configured from a .env file. See deploy/cloud-run/README.md.
set -euo pipefail

if ((BASH_VERSINFO[0] < 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] < 4))); then
    echo "error: bash 4.4 or newer is required (found $BASH_VERSION); on macOS: brew install bash" >&2
    exit 1
fi

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/../.." && pwd)

BASE_IMAGE_NAME=blender-mcp-service
SECRET_MASK='****'

# Git Bash on Windows rewrites arguments that look like POSIX paths
# (mount-path=/output, httpGet.path=/health) for native programs. Exclude only
# those prefixes: excluding everything breaks gcloud's own bash wrapper.
export MSYS2_ARG_CONV_EXCL="${MSYS2_ARG_CONV_EXCL:+$MSYS2_ARG_CONV_EXCL;}httpGet.path=;volume="

usage() {
    cat <<'EOF'
Usage: deploy/cloud-run/deploy.sh [options]

Builds the base image (Dockerfile) and the Cloud Run image (Dockerfile.cloudrun)
locally for linux/amd64, pushes the Cloud Run image to Artifact Registry with a
versioned tag, and deploys it to Cloud Run with the runtime parameters from .env.

Options:
  --env-file <path>  .env file to read (default: deploy/cloud-run/.env)
  --tag <tag>        Image tag to use instead of <chat-agent version>-<git sha>
  --skip-build       Deploy an image tag that is already in Artifact Registry
  --skip-push        Build the images locally only; no push and no deploy
  --dry-run          Validate .env and print what would run; change nothing
  -h, --help         Show this help

.env keys starting with CLOUDRUN_ configure this script:
  CLOUDRUN_PROJECT                required  Google Cloud project id
  CLOUDRUN_REGION                 required  Region, e.g. europe-west1
  CLOUDRUN_REPOSITORY             sceneforge
  CLOUDRUN_SERVICE                sceneforge-blender
  CLOUDRUN_IMAGE_NAME             sceneforge-chat-agent
  CLOUDRUN_BUCKET                 <project>-sceneforge-output  (mounted at /output)
  CLOUDRUN_SERVICE_ACCOUNT        <project number>-compute@developer.gserviceaccount.com
  CLOUDRUN_SECRET_KEYS            ANTHROPIC_API_KEY,API_KEYS  (stored in Secret Manager)
  CLOUDRUN_SECRET_PREFIX          <service>-  (secret id = prefix + key, lowercase, _ -> -)
  CLOUDRUN_CPU                    2
  CLOUDRUN_MEMORY                 4Gi
  CLOUDRUN_MIN_INSTANCES          0
  CLOUDRUN_MAX_INSTANCES          1
  CLOUDRUN_CONCURRENCY            1
  CLOUDRUN_TIMEOUT                900
  CLOUDRUN_ALLOW_UNAUTHENTICATED  true
  CLOUDRUN_HEALTH_TIMEOUT         300  (seconds to wait for /health after deploy)

All other keys are runtime parameters for the service: the keys in
CLOUDRUN_SECRET_KEYS become Secret Manager secrets, the rest plain environment
variables. Each deploy replaces the service's variables with exactly these.
EOF
}

die() { echo "error: $*" >&2; exit 1; }
warn() { echo "warning: $*" >&2; }
log() { echo "==> $*"; }

# Prints a command, shell-quoted, the way it would run.
print_cmd() {
    printf '+'
    printf ' %q' "$@"
    printf '\n'
}

# Runs a command, or only prints it in a dry run. Never pass secret values.
run() {
    print_cmd "$@"
    if ((DRY_RUN)); then
        return 0
    fi
    "$@"
}

# Like run, but discards the command's standard output (e.g. IAM policy dumps).
run_quiet() {
    print_cmd "$@"
    if ((DRY_RUN)); then
        return 0
    fi
    "$@" >/dev/null
}

# True if a read-only check command succeeds. Always false in a dry run, which
# makes no cloud calls.
exists() {
    if ((DRY_RUN)); then
        return 1
    fi
    "$@" >/dev/null 2>&1
}

require() {
    local tool
    for tool in "$@"; do
        command -v "$tool" >/dev/null 2>&1 || die "'$tool' is not installed or not on PATH"
    done
}

# ---------------------------------------------------------------------------
# Options

ENV_FILE="$SCRIPT_DIR/.env"
TAG_OVERRIDE=""
SKIP_BUILD=0
SKIP_PUSH=0
DRY_RUN=0

parse_args() {
    while (($#)); do
        case "$1" in
            --env-file)
                (($# >= 2)) || die "--env-file needs a path"
                ENV_FILE=$2
                shift 2
                ;;
            --env-file=*) ENV_FILE=${1#*=}; shift ;;
            --tag)
                (($# >= 2)) || die "--tag needs a value"
                TAG_OVERRIDE=$2
                shift 2
                ;;
            --tag=*) TAG_OVERRIDE=${1#*=}; shift ;;
            --skip-build) SKIP_BUILD=1; shift ;;
            --skip-push) SKIP_PUSH=1; shift ;;
            --dry-run) DRY_RUN=1; shift ;;
            -h | --help) usage; exit 0 ;;
            *) die "unknown option: $1 (see --help)" ;;
        esac
    done
    if ((SKIP_BUILD && SKIP_PUSH)); then
        die "--skip-build and --skip-push together leave nothing to do"
    fi
}

# ---------------------------------------------------------------------------
# .env parsing: data only, never sourced or expanded.

declare -A ENV_VALUES=()
ENV_KEYS=()

trim() {
    local s=$1
    s="${s#"${s%%[![:space:]]*}"}"
    s="${s%"${s##*[![:space:]]}"}"
    printf '%s' "$s"
}

parse_env() {
    local file=$1 line key value quote n=0
    if [[ ! -f $file ]]; then
        die "env file not found: $file
       Copy deploy/cloud-run/.env.example to deploy/cloud-run/.env and fill it in, or pass --env-file."
    fi
    while IFS= read -r line || [[ -n $line ]]; do
        n=$((n + 1))
        line=${line%$'\r'}
        line=$(trim "$line")
        [[ -z $line || $line == \#* ]] && continue
        if [[ $line =~ ^export[[:space:]]+ ]]; then
            line=${line#export}
            line=$(trim "$line")
        fi
        [[ $line == *=* ]] || die "$file:$n: expected KEY=VALUE"
        key=$(trim "${line%%=*}")
        value=$(trim "${line#*=}")
        [[ $key =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || die "$file:$n: invalid variable name '$key'"
        quote=${value:0:1}
        if ((${#value} >= 2)) && [[ ($quote == '"' || $quote == "'") && ${value: -1} == "$quote" ]]; then
            value=${value:1:${#value}-2}
        fi
        [[ -v ENV_VALUES[$key] ]] || ENV_KEYS+=("$key")
        ENV_VALUES[$key]=$value
    done <"$file"
}

# ---------------------------------------------------------------------------
# Configuration

KNOWN_SETTINGS=(
    CLOUDRUN_PROJECT CLOUDRUN_REGION CLOUDRUN_REPOSITORY CLOUDRUN_SERVICE
    CLOUDRUN_IMAGE_NAME CLOUDRUN_BUCKET CLOUDRUN_SERVICE_ACCOUNT
    CLOUDRUN_SECRET_KEYS CLOUDRUN_SECRET_PREFIX CLOUDRUN_CPU CLOUDRUN_MEMORY
    CLOUDRUN_MIN_INSTANCES CLOUDRUN_MAX_INSTANCES CLOUDRUN_CONCURRENCY
    CLOUDRUN_TIMEOUT CLOUDRUN_ALLOW_UNAUTHENTICATED CLOUDRUN_HEALTH_TIMEOUT
)

# Value of a .env key, or the default when it is missing or empty.
setting() {
    local value=${ENV_VALUES[$1]-}
    printf '%s' "${value:-${2-}}"
}

PLAIN_KEYS=()
SECRET_KEYS=()

resolve_config() {
    local key missing=() known
    for key in CLOUDRUN_PROJECT CLOUDRUN_REGION; do
        [[ -n ${ENV_VALUES[$key]-} ]] || missing+=("$key")
    done
    ((${#missing[@]} == 0)) || die "missing required setting(s) in $ENV_FILE: ${missing[*]}"

    PROJECT=$(setting CLOUDRUN_PROJECT)
    REGION=$(setting CLOUDRUN_REGION)
    REPOSITORY=$(setting CLOUDRUN_REPOSITORY sceneforge)
    SERVICE=$(setting CLOUDRUN_SERVICE sceneforge-blender)
    IMAGE_NAME=$(setting CLOUDRUN_IMAGE_NAME sceneforge-chat-agent)
    BUCKET=$(setting CLOUDRUN_BUCKET "$PROJECT-sceneforge-output")
    SERVICE_ACCOUNT=$(setting CLOUDRUN_SERVICE_ACCOUNT)
    SECRET_PREFIX=$(setting CLOUDRUN_SECRET_PREFIX "$SERVICE-")
    CPU=$(setting CLOUDRUN_CPU 2)
    MEMORY=$(setting CLOUDRUN_MEMORY 4Gi)
    MIN_INSTANCES=$(setting CLOUDRUN_MIN_INSTANCES 0)
    MAX_INSTANCES=$(setting CLOUDRUN_MAX_INSTANCES 1)
    CONCURRENCY=$(setting CLOUDRUN_CONCURRENCY 1)
    TIMEOUT=$(setting CLOUDRUN_TIMEOUT 900)
    ALLOW_UNAUTHENTICATED=$(setting CLOUDRUN_ALLOW_UNAUTHENTICATED true)
    HEALTH_TIMEOUT=$(setting CLOUDRUN_HEALTH_TIMEOUT 300)

    case "${ALLOW_UNAUTHENTICATED,,}" in
        true | yes | 1) ALLOW_UNAUTHENTICATED=true ;;
        false | no | 0) ALLOW_UNAUTHENTICATED=false ;;
        *) die "CLOUDRUN_ALLOW_UNAUTHENTICATED must be true or false, got '$ALLOW_UNAUTHENTICATED'" ;;
    esac
    [[ $HEALTH_TIMEOUT =~ ^[0-9]+$ ]] || die "CLOUDRUN_HEALTH_TIMEOUT must be a number of seconds"

    # Secret key list from CLOUDRUN_SECRET_KEYS (comma- or space-separated).
    local -A is_secret=()
    local raw
    raw=$(setting CLOUDRUN_SECRET_KEYS "ANTHROPIC_API_KEY,API_KEYS")
    for key in ${raw//,/ }; do
        [[ $key =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || die "CLOUDRUN_SECRET_KEYS: invalid key '$key'"
        [[ $key == CLOUDRUN_* ]] && die "CLOUDRUN_SECRET_KEYS: '$key' is a deployment setting, not a runtime parameter"
        [[ -n ${is_secret[$key]-} ]] && continue
        is_secret[$key]=1
        SECRET_KEYS+=("$key")
    done

    for key in "${ENV_KEYS[@]}"; do
        if [[ $key == CLOUDRUN_* ]]; then
            known=0
            [[ " ${KNOWN_SETTINGS[*]} " == *" $key "* ]] && known=1
            ((known)) || warn "unknown setting $key is ignored (see --help)"
        elif [[ -z ${is_secret[$key]-} ]]; then
            PLAIN_KEYS+=("$key")
        fi
    done

    missing=()
    for key in "${SECRET_KEYS[@]}"; do
        [[ -n ${ENV_VALUES[$key]-} ]] || missing+=("$key")
    done
    ((${#missing[@]} == 0)) || die "secret(s) missing or empty in $ENV_FILE: ${missing[*]}"
}

# Rejects runtime keys that Cloud Run reserves or that break the image's
# direct mode (the MCP server runs as a child process inside the container).
validate_runtime() {
    local key errors=()
    for key in "${PLAIN_KEYS[@]}" "${SECRET_KEYS[@]}"; do
        case "$key" in
            PORT) errors+=("PORT is set by Cloud Run; remove it (the container listens on \$PORT, 8080)") ;;
            K_*) errors+=("$key: K_* variables are reserved by Cloud Run") ;;
            CLOUD_RUN_*) errors+=("$key: CLOUD_RUN_* variables are reserved by Cloud Run") ;;
            APP_VERSION) errors+=("APP_VERSION is set by this script from the image tag; remove it") ;;
            BLENDER_CONTAINER)
                [[ -z ${ENV_VALUES[$key]} ]] ||
                    errors+=("BLENDER_CONTAINER must be empty: the Cloud Run image runs the MCP server in direct mode, not through docker exec")
                ;;
            HOST)
                [[ ${ENV_VALUES[$key]} == 0.0.0.0 ]] ||
                    errors+=("HOST must be 0.0.0.0 on Cloud Run (got '${ENV_VALUES[$key]}'); or remove it")
                ;;
        esac
    done
    if ((${#errors[@]})); then
        printf 'error: %s\n' "${errors[@]}" >&2
        echo "       (in $ENV_FILE; values from chat-agent/.env are for running on the host)" >&2
        exit 1
    fi
}

# ---------------------------------------------------------------------------
# Versioned image name

chat_agent_version() {
    local version
    version=$(sed -n '/^\[project\]/,/^\[/ s/^version[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
        "$REPO_ROOT/chat-agent/pyproject.toml" | head -n 1)
    [[ -n $version ]] || die "no version found in chat-agent/pyproject.toml [project]"
    printf '%s' "$version"
}

compute_tag() {
    local version stamp
    stamp=$(date -u +%Y%m%d%H%M%S)
    GIT_COMMIT=unknown
    DIRTY=0
    if GIT_COMMIT=$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null); then
        if [[ -n $(git -C "$REPO_ROOT" status --porcelain --untracked-files=no 2>/dev/null) ]]; then
            DIRTY=1
        fi
    else
        GIT_COMMIT=unknown
    fi

    if [[ -n $TAG_OVERRIDE ]]; then
        TAG=$TAG_OVERRIDE
        [[ $TAG =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]] || die "invalid image tag '$TAG'"
    else
        version=$(chat_agent_version)
        if [[ $GIT_COMMIT == unknown ]]; then
            TAG="$version-nogit-$stamp"
            warn "not a git checkout; using tag $TAG"
        elif ((DIRTY)); then
            TAG="$version-$GIT_COMMIT-dirty-$stamp"
            warn "uncommitted changes; using tag $TAG (commit first for a reusable tag)"
        else
            TAG="$version-$GIT_COMMIT"
        fi
    fi

    IMAGE_REPO="$REGION-docker.pkg.dev/$PROJECT/$REPOSITORY/$IMAGE_NAME"
    IMAGE="$IMAGE_REPO:$TAG"
    BASE_IMAGE="$BASE_IMAGE_NAME:$TAG"

    # Cloud Run label values: lowercase letters, digits, _ and -, at most 63.
    VERSION_LABEL=$(printf '%s' "${TAG,,}" | tr -c 'a-z0-9_-' '-')
    VERSION_LABEL=${VERSION_LABEL:0:63}
}

print_summary() {
    local key
    log "Deployment"
    printf '  %-16s %s\n' project "$PROJECT" region "$REGION" service "$SERVICE" \
        image "$IMAGE" bucket "gs://$BUCKET" \
        resources "cpu=$CPU memory=$MEMORY concurrency=$CONCURRENCY instances=$MIN_INSTANCES-$MAX_INSTANCES timeout=${TIMEOUT}s" \
        public "$ALLOW_UNAUTHENTICATED"
    log "Runtime variables"
    for key in "${PLAIN_KEYS[@]}"; do
        printf '  %s=%s\n' "$key" "${ENV_VALUES[$key]}"
    done
    printf '  %s=%s\n' APP_VERSION "$TAG"
    log "Secrets (Secret Manager)"
    for key in "${SECRET_KEYS[@]}"; do
        printf '  %s=%s  -> %s\n' "$key" "$SECRET_MASK" "$(secret_id "$key")"
    done
    if ((DRY_RUN)); then
        log "Dry run: commands are printed, not run; no docker or gcloud calls are made"
    fi
}

# ---------------------------------------------------------------------------
# gcloud on Windows: in Git Bash its wrapper finds the Microsoft Store python3
# stub; use the Python bundled with the SDK instead.

setup_gcloud_python() {
    local gcloud_path bundled
    [[ -n ${CLOUDSDK_PYTHON-} ]] && return 0
    gcloud_path=$(command -v gcloud 2>/dev/null) || return 0
    bundled="$(dirname "$gcloud_path")/../platform/bundledpython/python.exe"
    if [[ -f $bundled ]]; then
        export CLOUDSDK_PYTHON=$bundled
    fi
}

# ---------------------------------------------------------------------------
# Cloud resources

ensure_resources() {
    local number
    log "Checking APIs, repository and bucket (creating what is missing)"
    run gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
        secretmanager.googleapis.com storage.googleapis.com --project "$PROJECT" --quiet

    if ! exists gcloud artifacts repositories describe "$REPOSITORY" \
        --location "$REGION" --project "$PROJECT" --quiet; then
        ((DRY_RUN)) && echo "  # if missing:"
        run gcloud artifacts repositories create "$REPOSITORY" --repository-format=docker \
            --location "$REGION" --project "$PROJECT" --quiet
    fi

    if ! exists gcloud storage buckets describe "gs://$BUCKET" --project "$PROJECT" --quiet; then
        ((DRY_RUN)) && echo "  # if missing:"
        run gcloud storage buckets create "gs://$BUCKET" --location "$REGION" --project "$PROJECT" --quiet
    fi

    if [[ -z $SERVICE_ACCOUNT ]]; then
        if ((DRY_RUN)); then
            SERVICE_ACCOUNT="<project-number>-compute@developer.gserviceaccount.com"
        else
            number=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)' --quiet) ||
                die "cannot read the project number of $PROJECT (is gcloud logged in?)"
            SERVICE_ACCOUNT="$number-compute@developer.gserviceaccount.com"
        fi
    fi
    run_quiet gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
        --member "serviceAccount:$SERVICE_ACCOUNT" --role roles/storage.objectAdmin \
        --project "$PROJECT" --quiet
}

image_exists() {
    exists gcloud artifacts docker images describe "$IMAGE" --project "$PROJECT" --quiet
}

build_images() {
    if ((!DRY_RUN)); then
        require docker
    fi
    log "Building $BASE_IMAGE and $IMAGE (linux/amd64)"
    run docker build --platform linux/amd64 -t "$BASE_IMAGE" .
    run docker build --platform linux/amd64 -f Dockerfile.cloudrun \
        --build-arg "BASE_IMAGE=$BASE_IMAGE" \
        --build-arg "APP_VERSION=$TAG" \
        --build-arg "GIT_COMMIT=$GIT_COMMIT" \
        -t "$IMAGE" .
}

push_image() {
    log "Pushing $IMAGE"
    run gcloud auth configure-docker "$REGION-docker.pkg.dev" --quiet
    run docker push "$IMAGE"
}

# ---------------------------------------------------------------------------
# Secrets

secret_id() {
    local key=${1,,}
    printf '%s%s' "$SECRET_PREFIX" "${key//_/-}"
}

SECRET_REFS=()

sync_secrets() {
    local key id value current have version
    ((${#SECRET_KEYS[@]})) && log "Syncing secrets"
    for key in "${SECRET_KEYS[@]}"; do
        id=$(secret_id "$key")
        value=${ENV_VALUES[$key]}

        if ! exists gcloud secrets describe "$id" --project "$PROJECT" --quiet; then
            ((DRY_RUN)) && echo "  # if missing:"
            run gcloud secrets create "$id" --replication-policy automatic --project "$PROJECT" --quiet
        fi

        have=0
        if ((!DRY_RUN)) &&
            current=$(gcloud secrets versions access latest --secret "$id" --project "$PROJECT" --quiet 2>/dev/null && printf x); then
            current=${current%x}
            have=1
        fi

        if ((have)) && [[ $current == "$value" ]]; then
            echo "  $key: unchanged"
        else
            ((DRY_RUN)) && echo "  # if the value changed:"
            printf '+ printf %%s %s |%s\n' "$SECRET_MASK" \
                "$(print_cmd gcloud secrets versions add "$id" --data-file=- --project "$PROJECT" --quiet | cut -c2-)"
            if ((!DRY_RUN)); then
                printf '%s' "$value" |
                    gcloud secrets versions add "$id" --data-file=- --project "$PROJECT" --quiet >/dev/null ||
                    die "could not add a version to secret $id"
                echo "  $key: new version added"
            fi
        fi
        unset current value

        if ((DRY_RUN)); then
            version="<latest>"
        else
            version=$(gcloud secrets versions describe latest --secret "$id" --project "$PROJECT" \
                --format='value(name.basename())' --quiet) || die "cannot read the latest version of $id"
        fi
        run_quiet gcloud secrets add-iam-policy-binding "$id" \
            --member "serviceAccount:$SERVICE_ACCOUNT" --role roles/secretmanager.secretAccessor \
            --project "$PROJECT" --quiet
        SECRET_REFS+=("$key=$id:$version")
    done
}

# ---------------------------------------------------------------------------
# Deploy

TMP_DIR=""
cleanup() {
    if [[ -n $TMP_DIR ]]; then
        rm -rf "$TMP_DIR"
    fi
}
trap cleanup EXIT

# Writes the plain runtime variables as a YAML map; values single-quoted so
# commas, colons, quotes and # survive.
write_env_vars_file() {
    local file=$1 key value
    : >"$file"
    for key in "${PLAIN_KEYS[@]}" APP_VERSION; do
        if [[ $key == APP_VERSION ]]; then
            value=$TAG
        else
            value=${ENV_VALUES[$key]}
        fi
        printf "%s: '%s'\n" "$key" "${value//\'/\'\'}" >>"$file"
    done
}

deploy_service() {
    local env_vars_file args secrets
    TMP_DIR=$(mktemp -d)
    env_vars_file="$TMP_DIR/env-vars.yaml"
    write_env_vars_file "$env_vars_file"

    args=(
        run deploy "$SERVICE"
        --image "$IMAGE"
        --project "$PROJECT"
        --region "$REGION"
        --port 8080
        --cpu "$CPU"
        --memory "$MEMORY"
        --cpu-boost
        --concurrency "$CONCURRENCY"
        --min-instances "$MIN_INSTANCES"
        --max-instances "$MAX_INSTANCES"
        --timeout "$TIMEOUT"
        --execution-environment gen2
        --service-account "$SERVICE_ACCOUNT"
        --env-vars-file "$env_vars_file"
        --update-labels "version=$VERSION_LABEL"
        --add-volume "name=output,type=cloud-storage,bucket=$BUCKET"
        --add-volume-mount "volume=output,mount-path=/output"
        --startup-probe "httpGet.path=/health,initialDelaySeconds=5,periodSeconds=5,failureThreshold=24"
        --quiet
    )
    if ((${#SECRET_REFS[@]})); then
        secrets=$(IFS=,; printf '%s' "${SECRET_REFS[*]}")
        args+=(--set-secrets "$secrets")
    else
        args+=(--clear-secrets)
    fi
    if [[ $ALLOW_UNAUTHENTICATED == true ]]; then
        args+=(--allow-unauthenticated)
    else
        args+=(--no-allow-unauthenticated)
    fi

    log "Deploying $SERVICE"
    run gcloud "${args[@]}"
}

smoke_test() {
    local url auth=() deadline body
    if ((DRY_RUN)); then
        print_cmd gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" \
            --format='value(status.url)' --quiet
        print_cmd curl -fsS '<service url>/health'
        return 0
    fi
    url=$(gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" \
        --format='value(status.url)' --quiet) || die "cannot read the service URL"
    log "Deployed $IMAGE"
    echo "  URL: $url"
    if [[ $ALLOW_UNAUTHENTICATED != true ]]; then
        auth=(-H "Authorization: Bearer $(gcloud auth print-identity-token --quiet)")
    fi

    log "Waiting for $url/health (up to ${HEALTH_TIMEOUT}s; a cold start takes about 30 s)"
    deadline=$((SECONDS + HEALTH_TIMEOUT))
    while true; do
        if body=$(curl -fsS --max-time 60 "${auth[@]}" "$url/health" 2>&1); then
            echo "  /health: $body"
            return 0
        fi
        if ((SECONDS >= deadline)); then
            die "/health did not succeed within ${HEALTH_TIMEOUT}s: $body"
        fi
        sleep 5
    done
}

# ---------------------------------------------------------------------------

main() {
    parse_args "$@"
    parse_env "$ENV_FILE"
    resolve_config
    validate_runtime
    cd "$REPO_ROOT"
    compute_tag
    print_summary

    if ((SKIP_PUSH)); then
        build_images
        log "Built $IMAGE (not pushed, not deployed)"
        return 0
    fi

    if ((!DRY_RUN)); then
        require gcloud curl
        setup_gcloud_python
    fi

    ensure_resources

    if image_exists; then
        log "$IMAGE is already in Artifact Registry; skipping build and push"
    elif ((SKIP_BUILD)); then
        if ((DRY_RUN)); then
            echo "  # must exist (--skip-build):"
            print_cmd gcloud artifacts docker images describe "$IMAGE" --project "$PROJECT" --quiet
        else
            die "$IMAGE is not in Artifact Registry; build it first or pick an existing tag with --tag"
        fi
    else
        build_images
        push_image
    fi

    sync_secrets
    deploy_service
    smoke_test
}

main "$@"
