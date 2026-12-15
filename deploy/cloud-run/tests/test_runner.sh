# Smoke test for the test runner itself.

test_runner_runs_with_stubs_on_path() {
    deploy --help
    assert_rc 0 &&
        assert_out_contains "Usage:" &&
        assert_no_cloud_calls
}
