#!/usr/bin/env bash
# Offline tests for deploy/cloud-run/deploy.sh. Fake docker, gcloud, git and
# curl commands (tests/stubs) are put first on PATH, so nothing touches Docker
# or Google Cloud.
#
#   bash deploy/cloud-run/tests/run-tests.sh            # all tests
#   bash deploy/cloud-run/tests/run-tests.sh secret     # tests whose name contains "secret"
set -uo pipefail

TESTS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEPLOY_SH="$TESTS_DIR/../deploy.sh"
REPO_ROOT=$(cd "$TESTS_DIR/../../.." && pwd)
STUBS_DIR="$TESTS_DIR/stubs"

# Version the script reads from chat-agent/pyproject.toml.
CHAT_AGENT_VERSION=$(sed -n '/^\[project\]/,/^\[/ s/^version[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
    "$REPO_ROOT/chat-agent/pyproject.toml" | head -n 1)

# ---------------------------------------------------------------------------
# Per-test environment

setup() {
    WORK=$(mktemp -d)
    export STUB_LOG="$WORK/calls.log"
    export STUB_STATE="$WORK/state"
    mkdir -p "$STUB_STATE"
    : >"$STUB_LOG"
    unset STUB_FAIL STUB_GIT_SHA STUB_GIT_NONE STUB_GIT_DIRTY CLOUDSDK_PYTHON
    ENV_FILE="$WORK/test.env"
    cat >"$ENV_FILE" <<'EOF'
CLOUDRUN_PROJECT=test-project
CLOUDRUN_REGION=europe-west1
CLOUDRUN_HEALTH_TIMEOUT=0
ANTHROPIC_API_KEY=sk-ant-test-secret-1
API_KEYS=key-one,key-two
CLAUDE_MODEL=claude-sonnet-5-5
EOF
}

teardown() {
    rm -rf "$WORK"
}

# Writes the test .env from stdin, replacing the default one.
env_file() {
    cat >"$ENV_FILE"
}

# Runs deploy.sh with the stubs on PATH; sets OUT (stdout+stderr) and RC.
deploy() {
    OUT=$(PATH="$STUBS_DIR:$PATH" bash "$DEPLOY_SH" --env-file "$ENV_FILE" "$@" 2>&1)
    RC=$?
}

# Puts a secret with the given versions into the fake Secret Manager.
seed_secret() {
    local id=$1 n=0 value
    shift
    mkdir -p "$STUB_STATE/secret-$id"
    for value in "$@"; do
        n=$((n + 1))
        printf '%s' "$value" >"$STUB_STATE/secret-$id/$n"
    done
}

# Marks repository, bucket and both secrets as existing.
seed_existing() {
    touch "$STUB_STATE/repo" "$STUB_STATE/bucket"
    seed_secret sceneforge-blender-anthropic-api-key sk-ant-test-secret-1
    seed_secret sceneforge-blender-api-keys key-one,key-two
}

# ---------------------------------------------------------------------------
# Assertions: each records a failure and returns 1.

fail() {
    FAILED=1
    echo "    FAIL: $*"
    return 1
}

assert_rc() {
    [[ $RC == "$1" ]] || fail "exit code $RC, expected $1
$(sed 's/^/      | /' <<<"$OUT")"
}

assert_out_contains() {
    [[ $OUT == *"$1"* ]] || fail "output does not contain '$1'
$(sed 's/^/      | /' <<<"$OUT")"
}

assert_out_not_contains() {
    [[ $OUT != *"$1"* ]] || fail "output contains '$1'"
}

assert_log_contains() {
    grep -qF -- "$1" "$STUB_LOG" || fail "no call matching '$1'
$(sed 's/^/      | /' "$STUB_LOG")"
}

assert_log_not_contains() {
    ! grep -qF -- "$1" "$STUB_LOG" || fail "unexpected call matching '$1'
$(grep -F -- "$1" "$STUB_LOG" | sed 's/^/      | /')"
}

# Number of logged calls containing $1.
log_count() {
    grep -cF -- "$1" "$STUB_LOG" || true
}

assert_log_count() {
    local n
    n=$(log_count "$1")
    [[ $n == "$2" ]] || fail "$n calls matching '$1', expected $2"
}

# No logged call of the given command (docker, gcloud, git, curl).
assert_no_calls_to() {
    ! grep -q "^$1 " "$STUB_LOG" || fail "unexpected $1 call(s)
$(grep "^$1 " "$STUB_LOG" | sed 's/^/      | /')"
}

assert_no_cloud_calls() {
    assert_no_calls_to docker && assert_no_calls_to gcloud
}

# ---------------------------------------------------------------------------

for file in "$TESTS_DIR"/test_*.sh; do
    # shellcheck source=/dev/null
    source "$file"
done

filter=${1-}
passed=0
failed=0
failed_names=()
for name in $(declare -F | awk '{print $3}' | grep '^test_' | sort); do
    [[ -z $filter || $name == *"$filter"* ]] || continue
    FAILED=0
    setup
    echo "  $name"
    "$name" || FAILED=1
    teardown
    if ((FAILED)); then
        failed=$((failed + 1))
        failed_names+=("$name")
    else
        passed=$((passed + 1))
    fi
done

echo
echo "$passed passed, $failed failed"
if ((failed)); then
    printf '  failed: %s\n' "${failed_names[@]}"
    exit 1
fi
