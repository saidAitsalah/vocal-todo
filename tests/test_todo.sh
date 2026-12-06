#!/bin/sh
# Pure POSIX sh external verification suite for bin/todo.
# Designed to pass identically under dash and bash with:
#   env -i PATH="/usr/bin:/bin" dash tests/test_todo.sh
#   env -i PATH="/usr/bin:/bin" bash tests/test_todo.sh

set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH='' cd -- "${SCRIPT_DIR}/.." && pwd)
TODO_BIN="${ROOT_DIR}/bin/todo"

# Allow overriding which shell interprets bin/todo (defaults to current shell or /bin/sh).
TEST_SH="${TEST_SH:-/bin/sh}"

TMP_ROOT=""
PASS_COUNT=0
FAIL_COUNT=0

cleanup_suite() {
    if [ -n "${TMP_ROOT}" ] && [ -d "${TMP_ROOT}" ]; then
        chmod -R u+rwx -- "${TMP_ROOT}" 2>/dev/null || :
        rm -rf -- "${TMP_ROOT}" 2>/dev/null || :
    fi
}
trap 'cleanup_suite' EXIT INT TERM

make_sandbox() {
    _base="${TMPDIR:-/tmp}"
    _i=0
    while [ "${_i}" -lt 200 ]; do
        _d="${_base}/todo-test.$$.${_i}"
        if mkdir -- "${_d}" 2>/dev/null; then
            printf '%s\n' "${_d}"
            return 0
        fi
        _i=$((_i + 1))
    done
    printf 'FATAL: cannot create sandbox directory\n' >&2
    exit 1
}

TMP_ROOT=$(make_sandbox)

new_case_dir() {
    _d="${TMP_ROOT}/$1"
    mkdir -- "${_d}"
    printf '%s\n' "${_d}"
}

run_todo() {
    "${TEST_SH}" "${TODO_BIN}" "$@"
}

pass() {
    PASS_COUNT=$((PASS_COUNT + 1))
    printf 'PASS: %s\n' "$1"
}

fail() {
    FAIL_COUNT=$((FAIL_COUNT + 1))
    printf 'FAIL: %s\n' "$1" >&2
}

assert_eq() {
    _name=$1
    _got=$2
    _exp=$3
    if [ "${_got}" = "${_exp}" ]; then
        pass "${_name}"
    else
        fail "${_name} (expected=[${_exp}] got=[${_got}])"
    fi
}

assert_rc() {
    _name=$1
    _got=$2
    _exp=$3
    if [ "${_got}" -eq "${_exp}" ]; then
        pass "${_name}"
    else
        fail "${_name} (expected rc=${_exp}, got rc=${_got})"
    fi
}

file_sha256() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum -- "$1" | awk '{print $1}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 -- "$1" | awk '{print $1}'
    else
        cksum -- "$1" | awk '{print $1 ":" $2}'
    fi
}

# Unescape canonical field 5 (\\, \t, \n, \r) to verify lossless bijection.
unescape_field5() {
    LC_ALL=C TODO_ESC="$1" awk '
    BEGIN {
        s = ENVIRON["TODO_ESC"]
        n = length(s)
        out = ""
        for (i = 1; i <= n; i++) {
            c = substr(s, i, 1)
            if (c == "\\" && i < n) {
                nxt = substr(s, i + 1, 1)
                if (nxt == "\\") { out = out "\\"; i++; continue }
                if (nxt == "t")  { out = out "\t"; i++; continue }
                if (nxt == "n")  { out = out "\n"; i++; continue }
                if (nxt == "r")  { out = out "\r"; i++; continue }
            }
            out = out c
        }
        printf "%s", out
    }'
}

# ---------------------------------------------------------------------------
# 1. Core lifecycle, XDG_DATA_HOME, TODO_FILE, -f precedence, exit codes
# ---------------------------------------------------------------------------
test_core_and_xdg() {
    _d=$(new_case_dir "core")
    _xdg="${_d}/xdg"
    _custom="${_d}/custom.tsv"

    # Empty/missing file ls returns 0 and empty output
    _out=$(XDG_DATA_HOME="${_xdg}" run_todo ls)
    assert_eq "ls on non-existent file is empty" "${_out}" ""

    # XDG_DATA_HOME default path creation
    _id1=$(XDG_DATA_HOME="${_xdg}" run_todo add -- "First task")
    assert_eq "generated ID length is 6" "${#_id1}" "6"
    if [ -f "${_xdg}/todo/tasks.tsv" ]; then
        pass "XDG_DATA_HOME creates tasks.tsv"
    else
        fail "XDG_DATA_HOME did not create tasks.tsv"
    fi

    # Check 0600 permissions when POSIX permissions are supported (skip on MSYS/Windows where mode is synthetic)
    _os=$(uname -s 2>/dev/null || printf 'unknown')
    case "${_os}" in
        Linux)
            _mode=$(stat -c '%a' -- "${_xdg}/todo/tasks.tsv")
            assert_eq "tasks.tsv has 0600 permissions" "${_mode}" "600"
            ;;
        Darwin|*BSD)
            _mode=$(stat -f '%Lp' -- "${_xdg}/todo/tasks.tsv")
            assert_eq "tasks.tsv has 0600 permissions" "${_mode}" "600"
            ;;
        *) ;;
    esac

    # TODO_FILE overrides XDG_DATA_HOME, -f overrides TODO_FILE
    _id2=$(XDG_DATA_HOME="${_xdg}" TODO_FILE="${_custom}" run_todo add -- "Custom task")
    _out_xdg=$(XDG_DATA_HOME="${_xdg}" run_todo ls | wc -l | tr -d ' ')
    _out_cus=$(TODO_FILE="${_custom}" run_todo ls | wc -l | tr -d ' ')
    assert_eq "XDG file still has 1 task" "${_out_xdg}" "1"
    assert_eq "TODO_FILE has 1 task" "${_out_cus}" "1"

    _flag_file="${_d}/flag.tsv"
    _id3=$(TODO_FILE="${_custom}" run_todo -f "${_flag_file}" add -- "Flag task")
    _out_flag=$(run_todo -f "${_flag_file}" ls | awk -F '\t' '{print $1}')
    assert_eq "-f overrides TODO_FILE" "${_out_flag}" "${_id3}"

    # Prefix matching for done & rm, and filtering -o / -d / -a
    _pfx=$(printf '%s' "${_id2}" | cut -c1-4)
    TODO_FILE="${_custom}" run_todo "done" -- "${_pfx}"
    _open_n=$(TODO_FILE="${_custom}" run_todo ls -o | wc -l | tr -d ' ')
    _done_n=$(TODO_FILE="${_custom}" run_todo ls -d | wc -l | tr -d ' ')
    _all_n=$(TODO_FILE="${_custom}" run_todo ls -a | wc -l | tr -d ' ')
    assert_eq "done task excluded from ls -o" "${_open_n}" "0"
    assert_eq "done task included in ls -d" "${_done_n}" "1"
    assert_eq "done task included in ls -a" "${_all_n}" "1"

    # Idempotent done keeps original completion timestamp
    _ts1=$(TODO_FILE="${_custom}" run_todo ls -d | awk -F '\t' '{print $4}')
    TODO_FILE="${_custom}" run_todo "done" -- "${_id2}"
    _ts2=$(TODO_FILE="${_custom}" run_todo ls -d | awk -F '\t' '{print $4}')
    assert_eq "done is idempotent on completion timestamp" "${_ts2}" "${_ts1}"

    # Remove task
    TODO_FILE="${_custom}" run_todo rm -- "${_pfx}"
    _all_after=$(TODO_FILE="${_custom}" run_todo ls -a | wc -l | tr -d ' ')
    assert_eq "rm removes task" "${_all_after}" "0"

    # Error exit codes: missing ID -> 66, usage error -> 64
    set +e
    TODO_FILE="${_custom}" run_todo "done" -- "deadbe" >/dev/null 2>&1
    _rc_nf=$?
    TODO_FILE="${_custom}" run_todo add "   " >/dev/null 2>&1
    _rc_empty=$?
    TODO_FILE="${_custom}" run_todo bogus >/dev/null 2>&1
    _rc_cmd=$?
    set -e
    assert_rc "done on missing ID exits 66" "${_rc_nf}" 66
    assert_rc "add whitespace-only exits 64" "${_rc_empty}" 64
    assert_rc "unknown command exits 64" "${_rc_cmd}" 64
}

# ---------------------------------------------------------------------------
# 2. Adversarial input round-trip & zero code execution
# ---------------------------------------------------------------------------
test_adversarial_inputs() {
    _d=$(new_case_dir "adversarial")
    _f="${_d}/a=b tasks.tsv"
    _pwn="${_d}/PWNED"

    # Create decoy files to ensure globs never expand against CWD
    : > "${_d}/decoy1"
    : > "${_d}/decoy2"

    _tab=$(printf '\t')
    _nl=$(printf '\n')
    _cr=$(printf '\r')

    _cases_ok=1
    _idx=0
    for _payload in \
        "\$(touch ${_pwn})" \
        "\`touch ${_pwn}\`" \
        "-rf" \
        "--help" \
        "-" \
        "* ? [a-z] decoy*" \
        "single'quote and \"double\" quote" \
        'C:\new\tab\path\\end' \
        "col1${_tab}col2${_tab}col3" \
        "line1${_nl}line2${_cr}line3" \
        "UTF-8: café 日本語 🚀 é"
    do
        _idx=$((_idx + 1))
        _id=$(CDPATH='' cd -- "${_d}" && TODO_FILE="${_f}" run_todo add -- "${_payload}")
        _line=$(TODO_FILE="${_f}" run_todo ls | awk -F '\t' -v target="${_id}" '$1 == target { print; exit }')
        _nf=$(printf '%s\n' "${_line}" | awk -F '\t' '{print NF}')
        if [ "${_nf}" -ne 5 ]; then
            fail "adversarial #${_idx} broke 5-field TSV invariant (NF=${_nf})"
            _cases_ok=0
            continue
        fi
        _stored_tx=$(printf '%s\n' "${_line}" | awk -F '\t' '{print $5}')
        # Wrap with sentinel X so command substitution preserves trailing newlines
        _decoded=$(unescape_field5 "${_stored_tx}"; printf 'X')
        _expected="${_payload}X"
        if [ "${_decoded}" != "${_expected}" ]; then
            fail "adversarial #${_idx} round-trip mismatch"
            _cases_ok=0
        fi
    done

    if [ "${_cases_ok}" -eq 1 ]; then
        pass "all ${_idx} adversarial payloads round-tripped losslessly with NF=5"
    fi

    if [ ! -e "${_pwn}" ]; then
        pass "zero command injection from \$(...) and backticks"
    else
        fail "command injection executed!"
    fi
}

# ---------------------------------------------------------------------------
# 3. Hand-edited files: empty, missing trailing LF, comments, symlinks, ambiguous IDs
# ---------------------------------------------------------------------------
test_file_edge_cases() {
    _d=$(new_case_dir "edge")

    # 0-byte empty file
    _empty="${_d}/empty.tsv"
    : > "${_empty}"
    _out=$(TODO_FILE="${_empty}" run_todo ls)
    assert_eq "0-byte file ls succeeds cleanly" "${_out}" ""

    # Missing trailing newline + comment + blank line
    _notrail="${_d}/notrail.tsv"
    printf '# Work header\n\nabc111\topen\t2026-12-01T00:00:00Z\t-\tExisting task' > "${_notrail}"
    _new_id=$(TODO_FILE="${_notrail}" run_todo add -- "Appended task")
    _cnt=$(TODO_FILE="${_notrail}" run_todo ls | wc -l | tr -d ' ')
    assert_eq "missing trailing newline healed on add" "${_cnt}" "2"
    if grep -q '^# Work header$' -- "${_notrail}"; then
        pass "comments preserved verbatim across mutations"
    else
        fail "comments were lost during mutation"
    fi

    # Ambiguous ID prefix + all-or-nothing transaction
    _amb="${_d}/amb.tsv"
    printf 'aa1111\topen\t2026-12-01T00:00:00Z\t-\tOne\naa2222\topen\t2026-12-01T00:00:00Z\t-\tTwo\nbb3333\topen\t2026-12-01T00:00:00Z\t-\tThree\n' > "${_amb}"
    _h_before=$(file_sha256 "${_amb}")
    set +e
    TODO_FILE="${_amb}" run_todo "done" -- "bb3333" "aa" >/dev/null 2>&1
    _rc_amb=$?
    set -e
    _h_after=$(file_sha256 "${_amb}")
    assert_rc "ambiguous prefix exits 65" "${_rc_amb}" 65
    assert_eq "all-or-nothing leaves file untouched on ambiguous multi-ID" "${_h_after}" "${_h_before}"

    # Batch atomic stdin import
    _batch="${_d}/batch.tsv"
    _batch_ids=$(printf 'Alpha\n\nBeta\nGamma\n' | TODO_FILE="${_batch}" run_todo add -)
    _batch_n=$(printf '%s\n' "${_batch_ids}" | wc -l | tr -d ' ')
    assert_eq "batch add - adds 3 non-empty tasks" "${_batch_n}" "3"

    # Symlink preservation (on Unix/POSIX where ln -s creates real symlinks)
    _real="${_d}/real_tasks.tsv"
    _sym="${_d}/link_tasks.tsv"
    printf '111111\topen\t2026-12-01T00:00:00Z\t-\tInitial\n' > "${_real}"
    if ln -s "${_real}" "${_sym}" 2>/dev/null && [ -L "${_sym}" ]; then
        _sid=$(TODO_FILE="${_sym}" run_todo add -- "Via symlink")
        if [ -L "${_sym}" ] && grep -q "^${_sid}	" -- "${_real}"; then
            pass "symlink preserved and real target updated atomically"
        else
            fail "symlink was replaced instead of updating target"
        fi
    fi

    # Stale lockdir reclamation (dead PID + old timestamp)
    _stale_f="${_d}/stale.tsv"
    _stale_lock="${_d}/.stale.tsv.lock"
    mkdir -- "${_stale_lock}"
    printf '999999\n1000000000\n' > "${_stale_lock}/pid"
    _st_id=$(TODO_FILE="${_stale_f}" TODO_LOCK_STALE=2 run_todo add -- "After stale lock")
    assert_eq "stale lock reclaimed and task added" "${#_st_id}" "6"
    if [ ! -e "${_stale_lock}" ]; then
        pass "stale lock cleaned up after write"
    else
        fail "lockdir left behind after stale reclaim"
    fi
}

# ---------------------------------------------------------------------------
# 4. Parallel concurrency stress test (60 simultaneous writers)
# ---------------------------------------------------------------------------
test_concurrency_stress() {
    _d=$(new_case_dir "stress")
    _f="${_d}/stress.tsv"
    _workers=60
    _pids=""

    _i=1
    while [ "${_i}" -le "${_workers}" ]; do
        TODO_FILE="${_f}" TODO_LOCK_TIMEOUT=30 run_todo add -- "concurrent task ${_i}" >/dev/null &
        _pids="${_pids} $!"
        _i=$((_i + 1))
    done

    _worker_fail=0
    for _p in ${_pids}; do
        if ! wait "${_p}"; then
            _worker_fail=$((_worker_fail + 1))
        fi
    done

    assert_eq "all ${_workers} concurrent writers exited 0" "${_worker_fail}" "0"

    _line_cnt=$(TODO_FILE="${_f}" run_todo ls | wc -l | tr -d ' ')
    assert_eq "zero lost updates (${_workers}/${_workers} tasks present)" "${_line_cnt}" "${_workers}"

    _uniq_ids=$(TODO_FILE="${_f}" run_todo ls | awk -F '\t' '{print $1}' | sort -u | wc -l | tr -d ' ')
    assert_eq "all ${_workers} concurrent IDs are unique" "${_uniq_ids}" "${_workers}"

    _leftover=$(find "${_d}" -maxdepth 1 \( -name '*.lock*' -o -name '.todo.tmp.*' \) | wc -l | tr -d ' ')
    assert_eq "zero leftover lock or temp files after stress test" "${_leftover}" "0"
}

# ---------------------------------------------------------------------------
# 5. Failed-write immutability tests (read-only dir, read-only file, malformed)
# ---------------------------------------------------------------------------
test_immutability() {
    _d=$(new_case_dir "immutability")
    _ro_dir="${_d}/ro_dir"
    mkdir -- "${_ro_dir}"
    _f="${_ro_dir}/tasks.tsv"

    _id=$(TODO_FILE="${_f}" run_todo add -- "Immutable baseline")
    _orig_sha=$(file_sha256 "${_f}")

    # Test 5a: Read-only task file (chmod 0400)
    chmod 0400 -- "${_f}"
    set +e
    TODO_FILE="${_f}" run_todo add -- "Should fail ro file" >/dev/null 2>&1
    _rc_rof=$?
    set -e
    chmod 0600 -- "${_f}"
    _after_rof=$(file_sha256 "${_f}")

    # Note: root ignores chmod 0400/0500 on Linux unless non-root; handle gracefully if uid==0
    _uid=$(id -u)
    if [ "${_uid}" -ne 0 ]; then
        assert_rc "write to read-only file exits 73" "${_rc_rof}" 73
        assert_eq "sha256 unchanged after read-only file attempt" "${_after_rof}" "${_orig_sha}"

        # Test 5b: Read-only parent directory (chmod 0500)
        chmod 0500 -- "${_ro_dir}"
        set +e
        TODO_FILE="${_f}" run_todo add -- "Should fail ro dir" >/dev/null 2>&1
        _rc_rod_add=$?
        TODO_FILE="${_f}" run_todo "done" -- "${_id}" >/dev/null 2>&1
        _rc_rod_done=$?
        TODO_FILE="${_f}" run_todo rm -- "${_id}" >/dev/null 2>&1
        _rc_rod_rm=$?
        set -e
        chmod 0700 -- "${_ro_dir}"
        _after_rod=$(file_sha256 "${_f}")
        assert_rc "add in read-only dir exits 73" "${_rc_rod_add}" 73
        assert_rc "done in read-only dir exits 73" "${_rc_rod_done}" 73
        assert_rc "rm in read-only dir exits 73" "${_rc_rod_rm}" 73
        assert_eq "sha256 unchanged after read-only dir attempts" "${_after_rod}" "${_orig_sha}"
    else
        printf 'SKIP: read-only chmod tests skipped when running as root (uid=0)\n'
    fi

    # Test 5c: Malformed task file must abort with 65 without mutating
    _bad="${_d}/malformed.tsv"
    printf 'good01\topen\t2026-12-01T00:00:00Z\t-\tGood\nbroken_line_no_tabs\n' > "${_bad}"
    _bad_sha=$(file_sha256 "${_bad}")
    set +e
    TODO_FILE="${_bad}" run_todo ls >/dev/null 2>&1
    _rc_bad_ls=$?
    TODO_FILE="${_bad}" run_todo add -- "Nope" >/dev/null 2>&1
    _rc_bad_add=$?
    TODO_FILE="${_bad}" run_todo "done" -- "good01" >/dev/null 2>&1
    _rc_bad_done=$?
    set -e
    _bad_sha_after=$(file_sha256 "${_bad}")
    assert_rc "malformed file ls exits 65" "${_rc_bad_ls}" 65
    assert_rc "malformed file add exits 65" "${_rc_bad_add}" 65
    assert_rc "malformed file done exits 65" "${_rc_bad_done}" 65
    assert_eq "sha256 unchanged on malformed file" "${_bad_sha_after}" "${_bad_sha}"

    _leftover=$(find "${_d}" \( -name '*.lock*' -o -name '.todo.tmp.*' \) | wc -l | tr -d ' ')
    assert_eq "zero leftover temp/lock files after failed writes" "${_leftover}" "0"
}

# ---------------------------------------------------------------------------
# 6. Piped ANSI-free & SIGPIPE check (pure shell)
# ---------------------------------------------------------------------------
test_pipe_and_sigpipe() {
    _d=$(new_case_dir "pipe")
    _f="${_d}/pipe.tsv"

    # Populate 200 tasks via batch stdin
    awk 'BEGIN { for (i = 1; i <= 200; i++) printf "Task number %d\n", i }' \
        | TODO_FILE="${_f}" run_todo add - >/dev/null

    # Zero ESC (0x1b) bytes on piped output
    _esc_count=$(TODO_FILE="${_f}" run_todo ls | LC_ALL=C tr -cd '\033' | wc -c | tr -d ' ')
    assert_eq "piped ls output contains zero ESC bytes" "${_esc_count}" "0"

    # SIGPIPE: todo ls | head -n 1 produces 1 line and zero stderr
    _err_file="${_d}/sigpipe.err"
    _first=$(TODO_FILE="${_f}" run_todo ls 2>"${_err_file}" | head -n 1)
    _err_bytes=$(wc -c < "${_err_file}" | tr -d ' ')
    _nf=$(printf '%s\n' "${_first}" | awk -F '\t' '{print NF}')
    assert_eq "todo ls | head -n 1 outputs valid 5-field line" "${_nf}" "5"
    assert_eq "todo ls | head -n 1 produces zero stderr bytes" "${_err_bytes}" "0"
}

main() {
    test_core_and_xdg
    test_adversarial_inputs
    test_file_edge_cases
    test_concurrency_stress
    test_immutability
    test_pipe_and_sigpipe

    printf '\nSummary (%s): %d passed, %d failed\n' "${TEST_SH}" "${PASS_COUNT}" "${FAIL_COUNT}"
    if [ "${FAIL_COUNT}" -ne 0 ]; then
        exit 1
    fi
}

main "$@"
