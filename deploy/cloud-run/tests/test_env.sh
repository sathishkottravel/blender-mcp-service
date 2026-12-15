# .env loading, parsing, config resolution and validation.

# Value of KEY in the env-vars YAML the stub gcloud captured from the deploy.
deployed_var() {
    sed -n "s/^$1: '\(.*\)'\$/\1/p" "$STUB_STATE/env-vars.yaml" | sed "s/''/'/g"
}

# ---------------------------------------------------------------------------
# Loading

test_env_missing_file_points_to_example() {
    rm "$ENV_FILE"
    deploy --dry-run
    assert_rc 1 &&
        assert_out_contains "env file not found: $ENV_FILE" &&
        assert_out_contains ".env.example" &&
        assert_no_cloud_calls
}

test_env_default_file_is_next_to_script() {
    OUT=$(PATH="$STUBS_DIR:$PATH" bash "$DEPLOY_SH" --dry-run 2>&1)
    RC=$?
    # Either the user's own deploy/cloud-run/.env is used, or its absence is reported.
    if [[ -f "$TESTS_DIR/../.env" ]]; then
        [[ $OUT != *"env file not found"* ]] || fail "default .env not used"
    else
        assert_rc 1 && assert_out_contains "deploy/cloud-run/.env"
    fi
}

# ---------------------------------------------------------------------------
# Parsing

test_env_parses_crlf_quotes_export_and_special_values() {
    printf '%s\r\n' \
        '# comment' \
        '' \
        'CLOUDRUN_PROJECT=test-project' \
        'export CLOUDRUN_REGION="europe-west1"' \
        'CLOUDRUN_HEALTH_TIMEOUT=0' \
        "ANTHROPIC_API_KEY='sk-ant \$HOME #1'" \
        'API_KEYS=abc=,def' \
        'CLAUDE_MODEL="claude-sonnet-5-5"' \
        'SINGLE=it'"'"'s' \
        'HASHED=abc # not a comment' \
        'X=$(touch '"$WORK"'/pwned)' >"$ENV_FILE"
    printf 'LAST=no-newline' >>"$ENV_FILE"
    deploy
    assert_rc 0 &&
        assert_log_contains "--region europe-west1" &&
        [[ $(deployed_var CLAUDE_MODEL) == claude-sonnet-5-5 ]] || fail "CLAUDE_MODEL: '$(deployed_var CLAUDE_MODEL)'"
    [[ $(deployed_var SINGLE) == "it's" ]] || fail "SINGLE: '$(deployed_var SINGLE)'"
    [[ $(deployed_var HASHED) == "abc # not a comment" ]] || fail "HASHED: '$(deployed_var HASHED)'"
    [[ $(deployed_var X) == "\$(touch $WORK/pwned)" ]] || fail "X: '$(deployed_var X)'"
    [[ $(deployed_var LAST) == no-newline ]] || fail "LAST: '$(deployed_var LAST)'"
    [[ ! -e $WORK/pwned ]] || fail "command substitution in .env was executed"
    [[ $(cat "$STUB_STATE/secret-sceneforge-blender-anthropic-api-key/1") == 'sk-ant $HOME #1' ]] ||
        fail "ANTHROPIC_API_KEY secret: '$(cat "$STUB_STATE/secret-sceneforge-blender-anthropic-api-key/1")'"
    [[ $(cat "$STUB_STATE/secret-sceneforge-blender-api-keys/1") == 'abc=,def' ]] ||
        fail "API_KEYS secret: '$(cat "$STUB_STATE/secret-sceneforge-blender-api-keys/1")'"
    ! grep -q $'\r' "$STUB_STATE/env-vars.yaml" || fail "CR left in values"
}

test_env_invalid_line_reports_file_and_line() {
    printf 'CLOUDRUN_PROJECT=p\nCLOUDRUN_REGION=r\nnot a key value line\n' >"$ENV_FILE"
    deploy --dry-run
    assert_rc 1 &&
        assert_out_contains "$ENV_FILE:3: expected KEY=VALUE" &&
        assert_no_cloud_calls
}

test_env_invalid_key_name_reports_line() {
    printf 'CLOUDRUN_PROJECT=p\n1BAD=x\n' >"$ENV_FILE"
    deploy --dry-run
    assert_rc 1 &&
        assert_out_contains "$ENV_FILE:2: invalid variable name '1BAD'"
}

# ---------------------------------------------------------------------------
# Settings vs runtime parameters

test_env_settings_never_reach_the_service() {
    deploy
    assert_rc 0 || return 1
    ! grep -q '^CLOUDRUN_' "$STUB_STATE/env-vars.yaml" || fail "CLOUDRUN_* key in env vars"
    [[ $(deployed_var CLAUDE_MODEL) == claude-sonnet-5-5 ]] || fail "CLAUDE_MODEL missing"
    assert_log_not_contains "CLOUDRUN_"
}

test_env_secrets_are_not_plain_variables() {
    deploy
    assert_rc 0 || return 1
    ! grep -q '^ANTHROPIC_API_KEY:\|^API_KEYS:' "$STUB_STATE/env-vars.yaml" || fail "secret in plain env vars"
}

test_env_missing_required_settings_fail_before_cloud_calls() {
    env_file <<'EOF'
ANTHROPIC_API_KEY=a
API_KEYS=b
EOF
    deploy
    assert_rc 1 &&
        assert_out_contains "missing required setting(s)" &&
        assert_out_contains "CLOUDRUN_PROJECT CLOUDRUN_REGION" &&
        assert_no_cloud_calls
}

test_env_empty_secret_fails_before_cloud_calls() {
    env_file <<'EOF'
CLOUDRUN_PROJECT=test-project
CLOUDRUN_REGION=europe-west1
ANTHROPIC_API_KEY=
EOF
    deploy
    assert_rc 1 &&
        assert_out_contains "secret(s) missing or empty" &&
        assert_out_contains "ANTHROPIC_API_KEY API_KEYS" &&
        assert_no_cloud_calls
}

test_env_custom_secret_keys() {
    env_file <<'EOF'
CLOUDRUN_PROJECT=test-project
CLOUDRUN_REGION=europe-west1
CLOUDRUN_HEALTH_TIMEOUT=0
CLOUDRUN_SECRET_KEYS=ANTHROPIC_API_KEY
CLOUDRUN_SECRET_PREFIX=prod-
ANTHROPIC_API_KEY=a
API_KEYS=b
EOF
    deploy
    assert_rc 0 &&
        assert_log_contains "--set-secrets ANTHROPIC_API_KEY=prod-anthropic-api-key:1" || return 1
    [[ $(deployed_var API_KEYS) == b ]] || fail "API_KEYS should be a plain variable"
}

test_env_unknown_setting_warns() {
    echo "CLOUDRUN_REGOIN=typo" >>"$ENV_FILE"
    deploy --dry-run
    assert_rc 0 && assert_out_contains "unknown setting CLOUDRUN_REGOIN"
}

test_env_defaults_in_summary() {
    deploy --dry-run
    assert_rc 0 &&
        assert_out_contains "sceneforge-blender" &&
        assert_out_contains "gs://test-project-sceneforge-output" &&
        assert_out_contains "cpu=2 memory=4Gi concurrency=1 instances=0-1 timeout=900s"
}

# ---------------------------------------------------------------------------
# Reserved keys: one test per rule

expect_rejected() {
    echo "$1" >>"$ENV_FILE"
    deploy --dry-run
    assert_rc 1 && assert_out_contains "$2" && assert_no_cloud_calls
}

test_env_rejects_port() {
    expect_rejected "PORT=8000" "PORT is set by Cloud Run"
}

test_env_rejects_k_prefix() {
    expect_rejected "K_SERVICE=x" "K_SERVICE: K_* variables are reserved"
}

test_env_rejects_cloud_run_prefix() {
    expect_rejected "CLOUD_RUN_JOB=x" "CLOUD_RUN_JOB: CLOUD_RUN_* variables are reserved"
}

test_env_rejects_app_version() {
    expect_rejected "APP_VERSION=1" "APP_VERSION is set by this script"
}

test_env_rejects_blender_container() {
    expect_rejected "BLENDER_CONTAINER=blender-mcp-service" "BLENDER_CONTAINER must be empty"
}

test_env_allows_empty_blender_container() {
    echo "BLENDER_CONTAINER=" >>"$ENV_FILE"
    deploy --dry-run
    assert_rc 0
}

test_env_rejects_host_other_than_any() {
    expect_rejected "HOST=127.0.0.1" "HOST must be 0.0.0.0"
}

test_env_allows_host_any() {
    echo "HOST=0.0.0.0" >>"$ENV_FILE"
    deploy --dry-run
    assert_rc 0
}
