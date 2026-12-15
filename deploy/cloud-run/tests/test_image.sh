# Versioned tag, build, push and reuse of existing tags.

REGISTRY_IMAGE="europe-west1-docker.pkg.dev/test-project/sceneforge/sceneforge-chat-agent"

# ---------------------------------------------------------------------------
# Tag

test_image_tag_clean_checkout() {
    deploy --dry-run
    assert_rc 0 &&
        assert_out_contains "$REGISTRY_IMAGE:$CHAT_AGENT_VERSION-09a3435" &&
        assert_out_not_contains "dirty" &&
        assert_out_contains "APP_VERSION=$CHAT_AGENT_VERSION-09a3435"
}

test_image_tag_dirty_checkout() {
    export STUB_GIT_DIRTY=1
    deploy --dry-run
    assert_rc 0 &&
        [[ $OUT =~ $CHAT_AGENT_VERSION-09a3435-dirty-[0-9]{14} ]] || fail "no dirty tag in output"
    assert_out_contains "warning: uncommitted changes"
}

test_image_tag_without_git() {
    export STUB_GIT_NONE=1
    deploy --dry-run
    assert_rc 0 &&
        [[ $OUT =~ $CHAT_AGENT_VERSION-nogit-[0-9]{14} ]] || fail "no nogit tag in output"
}

test_image_tag_override() {
    export STUB_GIT_DIRTY=1
    deploy --dry-run --tag 1.2.3-hotfix
    assert_rc 0 &&
        assert_out_contains "$REGISTRY_IMAGE:1.2.3-hotfix" &&
        assert_out_not_contains "dirty"
}

test_image_tag_override_invalid() {
    deploy --dry-run --tag "bad tag"
    assert_rc 1 && assert_out_contains "invalid image tag"
}

test_image_version_label_is_sanitized() {
    deploy --tag "1.2.3-RC.1"
    assert_rc 0 && assert_log_contains "--update-labels version=1-2-3-rc-1"
}

# ---------------------------------------------------------------------------
# Build and push

test_image_default_builds_and_pushes() {
    local tag="$CHAT_AGENT_VERSION-09a3435"
    deploy
    assert_rc 0 &&
        assert_log_contains "docker build --platform linux/amd64 -t blender-mcp-service:$tag ." &&
        assert_log_contains "docker build --platform linux/amd64 -f Dockerfile.cloudrun --build-arg BASE_IMAGE=blender-mcp-service:$tag --build-arg APP_VERSION=$tag --build-arg GIT_COMMIT=09a3435 -t $REGISTRY_IMAGE:$tag ." &&
        assert_log_contains "gcloud auth configure-docker europe-west1-docker.pkg.dev --quiet" &&
        assert_log_contains "docker push $REGISTRY_IMAGE:$tag" || return 1
    # Order: base image, Cloud Run image, push, then deploy.
    local order
    order=$(grep -nE "docker build|docker push|gcloud run deploy" "$STUB_LOG" | cut -d' ' -f1-3 | tr '\n' ' ')
    [[ $order == *"docker build --platform"*"docker build --platform"*"docker push"*"gcloud run deploy"* ]] ||
        fail "unexpected order: $order"
}

test_image_existing_tag_skips_build_and_push() {
    touch "$STUB_STATE/image"
    deploy
    assert_rc 0 &&
        assert_out_contains "already in Artifact Registry; skipping build and push" &&
        assert_log_not_contains "docker build" &&
        assert_log_not_contains "docker push" &&
        assert_log_contains "gcloud run deploy"
}

test_image_skip_build_deploys_existing_tag() {
    touch "$STUB_STATE/image"
    deploy --skip-build --tag 0.1.0-09a3435
    assert_rc 0 &&
        assert_no_calls_to docker &&
        assert_log_contains "--image $REGISTRY_IMAGE:0.1.0-09a3435"
}

test_image_skip_build_missing_tag_fails_before_deploy() {
    deploy --skip-build --tag 0.0.9-missing
    assert_rc 1 &&
        assert_out_contains "is not in Artifact Registry" &&
        assert_no_calls_to docker &&
        assert_log_not_contains "gcloud run deploy"
}

test_image_skip_push_builds_only() {
    deploy --skip-push
    assert_rc 0 &&
        assert_log_count "docker build" 2 &&
        assert_log_not_contains "docker push" &&
        assert_no_calls_to gcloud &&
        assert_out_contains "not pushed, not deployed"
}

test_image_failed_push_stops_before_deploy() {
    export STUB_FAIL="docker push"
    deploy
    assert_rc 1 &&
        assert_log_not_contains "gcloud run deploy" &&
        assert_log_not_contains "gcloud secrets"
}

test_image_failed_build_stops_before_push() {
    export STUB_FAIL="docker build"
    deploy
    assert_rc 1 && assert_log_not_contains "docker push"
}
