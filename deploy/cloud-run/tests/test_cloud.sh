# Cloud resources, secrets, the deploy command, dry run and the smoke test.

SECRET_A=sceneforge-blender-anthropic-api-key
SECRET_B=sceneforge-blender-api-keys

# ---------------------------------------------------------------------------
# Resources

test_cloud_new_project_creates_each_resource_once() {
    deploy
    assert_rc 0 &&
        assert_log_contains "gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com storage.googleapis.com --project test-project" &&
        assert_log_count "gcloud artifacts repositories create" 1 &&
        assert_log_count "gcloud storage buckets create gs://test-project-sceneforge-output" 1 &&
        assert_log_count "gcloud secrets create $SECRET_A" 1 &&
        assert_log_count "gcloud secrets create $SECRET_B" 1 &&
        assert_log_contains "--member serviceAccount:123456789-compute@developer.gserviceaccount.com --role roles/storage.objectAdmin"
}

test_cloud_existing_resources_create_nothing() {
    seed_existing
    deploy
    assert_rc 0 &&
        assert_log_not_contains " create " &&
        assert_log_not_contains "secrets versions add" &&
        assert_log_contains "gcloud run deploy"
}

test_cloud_custom_service_account_and_bucket() {
    cat >>"$ENV_FILE" <<'EOF'
CLOUDRUN_SERVICE_ACCOUNT=runner@test-project.iam.gserviceaccount.com
CLOUDRUN_BUCKET=my-bucket
EOF
    deploy
    assert_rc 0 &&
        assert_log_not_contains "gcloud projects describe" &&
        assert_log_contains "--service-account runner@test-project.iam.gserviceaccount.com" &&
        assert_log_contains "bucket=my-bucket"
}

test_cloud_all_gcloud_calls_name_the_project() {
    deploy
    assert_rc 0 || return 1
    local missing
    missing=$(grep '^gcloud ' "$STUB_LOG" | grep -v -- '--project test-project' |
        grep -v '^gcloud auth configure-docker' |
        grep -v '^gcloud projects describe test-project ' || true)
    [[ -z $missing ]] || fail "gcloud calls without --project:
$missing"
}

# ---------------------------------------------------------------------------
# Secrets

test_cloud_secrets_first_deploy_adds_version_1() {
    deploy
    assert_rc 0 &&
        assert_log_contains "--set-secrets ANTHROPIC_API_KEY=$SECRET_A:1\\,API_KEYS=$SECRET_B:1" || return 1
    [[ $(cat "$STUB_STATE/secret-$SECRET_A/1") == sk-ant-test-secret-1 ]] || fail "secret value not stored"
}

test_cloud_secrets_unchanged_value_adds_no_version() {
    seed_secret $SECRET_A old sk-ant-test-secret-1
    seed_secret $SECRET_B key-one,key-two
    deploy
    assert_rc 0 &&
        assert_log_not_contains "secrets versions add" &&
        assert_out_contains "ANTHROPIC_API_KEY: unchanged" &&
        assert_log_contains "--set-secrets ANTHROPIC_API_KEY=$SECRET_A:2\\,API_KEYS=$SECRET_B:1"
}

test_cloud_secrets_changed_value_adds_and_pins_new_version() {
    seed_secret $SECRET_A sk-ant-old
    seed_secret $SECRET_B key-one,key-two
    deploy
    assert_rc 0 &&
        assert_log_count "secrets versions add $SECRET_A" 1 &&
        assert_log_not_contains "secrets versions add $SECRET_B" &&
        assert_log_contains "--set-secrets ANTHROPIC_API_KEY=$SECRET_A:2\\,API_KEYS=$SECRET_B:1" || return 1
    [[ $(cat "$STUB_STATE/secret-$SECRET_A/2") == sk-ant-test-secret-1 ]] || fail "new version has wrong value"
}

test_cloud_secrets_grant_access_to_service_account() {
    deploy
    assert_rc 0 &&
        assert_log_contains "gcloud secrets add-iam-policy-binding $SECRET_A --member serviceAccount:123456789-compute@developer.gserviceaccount.com --role roles/secretmanager.secretAccessor"
}

test_cloud_secret_values_never_in_argv_or_output() {
    seed_secret $SECRET_A sk-ant-old
    deploy
    assert_rc 0 || return 1
    ! grep -q "sk-ant-test-secret-1\|key-one" "$STUB_LOG" || fail "secret value in a command line"
    assert_out_not_contains "sk-ant-test-secret-1" &&
        assert_out_not_contains "key-one"
}

test_cloud_empty_secret_keys_setting_uses_defaults() {
    echo "CLOUDRUN_SECRET_KEYS=" >>"$ENV_FILE"
    deploy
    assert_rc 0 && assert_log_contains "--set-secrets ANTHROPIC_API_KEY="
}

# ---------------------------------------------------------------------------
# Deploy command

test_cloud_deploy_uses_recommended_settings() {
    local tag="$CHAT_AGENT_VERSION-09a3435"
    deploy
    assert_rc 0 &&
        assert_log_contains "gcloud run deploy sceneforge-blender --image europe-west1-docker.pkg.dev/test-project/sceneforge/sceneforge-chat-agent:$tag --project test-project --region europe-west1 --port 8080 --cpu 2 --memory 4Gi --cpu-boost --concurrency 1 --min-instances 0 --max-instances 1 --timeout 900 --execution-environment gen2" &&
        assert_log_contains "--update-labels version=${tag//./-}" &&
        assert_log_contains "--add-volume name=output\\,type=cloud-storage\\,bucket=test-project-sceneforge-output" &&
        assert_log_contains "--add-volume-mount volume=output\\,mount-path=/output" &&
        assert_log_contains "--startup-probe httpGet.path=/health\\,initialDelaySeconds=5\\,periodSeconds=5\\,failureThreshold=24" &&
        assert_log_contains "--allow-unauthenticated"
}

test_cloud_deploy_private_service() {
    echo "CLOUDRUN_ALLOW_UNAUTHENTICATED=false" >>"$ENV_FILE"
    deploy
    assert_rc 0 &&
        assert_log_contains "--no-allow-unauthenticated" &&
        assert_log_contains "curl -fsS --max-time 60 -H Authorization:\\ Bearer\\ identity-token"
}

test_cloud_deploy_env_vars_file_round_trips_and_is_removed() {
    cat >>"$ENV_FILE" <<'EOF'
COMMAS=a,b,c
QUOTES=it's "quoted"
HASH=abc # def
COLON=key: value
EOF
    deploy
    assert_rc 0 || return 1
    local yaml="$STUB_STATE/env-vars.yaml"
    grep -qx "COMMAS: 'a,b,c'" "$yaml" || fail "COMMAS: $(grep COMMAS "$yaml")"
    grep -qx "QUOTES: 'it''s \"quoted\"'" "$yaml" || fail "QUOTES: $(grep QUOTES "$yaml")"
    grep -qx "HASH: 'abc # def'" "$yaml" || fail "HASH: $(grep HASH "$yaml")"
    grep -qx "COLON: 'key: value'" "$yaml" || fail "COLON: $(grep COLON "$yaml")"
    grep -qx "APP_VERSION: '$CHAT_AGENT_VERSION-09a3435'" "$yaml" || fail "APP_VERSION missing"
    [[ ! -e $(cat "$STUB_STATE/env-vars-path") ]] || fail "temp env vars file not deleted"
}

test_cloud_failed_deploy_skips_smoke_test() {
    export STUB_FAIL="gcloud run deploy"
    deploy
    assert_rc 1 &&
        assert_no_calls_to curl &&
        assert_log_not_contains "gcloud run services describe"
}

# ---------------------------------------------------------------------------
# Dry run

test_cloud_dry_run_changes_nothing() {
    deploy --dry-run
    assert_rc 0 &&
        assert_no_cloud_calls &&
        assert_no_calls_to curl &&
        assert_out_contains "Dry run" &&
        assert_out_contains "+ gcloud run deploy sceneforge-blender" &&
        assert_out_contains "+ docker build --platform linux/amd64" &&
        assert_out_contains "ANTHROPIC_API_KEY=****" &&
        assert_out_contains "CLAUDE_MODEL=claude-sonnet-5-5" &&
        assert_out_not_contains "sk-ant-test-secret-1" &&
        assert_out_not_contains "key-one" || return 1
    [[ -z $(ls "$STUB_STATE") ]] || fail "dry run changed stub state: $(ls "$STUB_STATE")"
}

test_cloud_dry_run_skip_build() {
    deploy --dry-run --skip-build --tag 0.1.0-abc1234
    assert_rc 0 &&
        assert_no_cloud_calls &&
        assert_out_contains "# must exist (--skip-build):" &&
        assert_out_not_contains "+ docker build"
}

# ---------------------------------------------------------------------------
# Smoke test

test_cloud_smoke_test_reports_url_and_health() {
    deploy
    assert_rc 0 &&
        assert_out_contains "URL: https://sceneforge-blender-test.a.run.app" &&
        assert_out_contains "/health: {\"status\":\"ok\"" &&
        assert_log_contains "curl -fsS --max-time 60 https://sceneforge-blender-test.a.run.app/health"
}

test_cloud_smoke_test_failure_exits_non_zero() {
    export STUB_FAIL="curl"
    deploy
    assert_rc 1 && assert_out_contains "/health did not succeed within 0s"
}
