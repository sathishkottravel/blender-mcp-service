# Shared helpers for the fake commands in this folder.

# Appends one line per call to $STUB_LOG: the command and its shell-quoted argv.
stub_log() {
    {
        printf '%s' "$1"
        shift
        printf ' %q' "$@"
        printf '\n'
    } >>"$STUB_LOG"
}

# Exits 1 when the call starts with $STUB_FAIL (e.g. STUB_FAIL="docker push").
stub_should_fail() {
    local call="$*"
    if [[ -n ${STUB_FAIL-} && $call == "$STUB_FAIL"* ]]; then
        echo "stub: failing '$call'" >&2
        exit 1
    fi
}
