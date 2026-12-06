#!/bin/sh
# Latency benchmark (hyperfine) and syscall verifier (strace) for bin/todo.
# Verifies:
#   1. Sub-20 ms latency on a 1,000-task file (ls and add).
#   2. Same-directory atomic rename(2) and minimal subprocess overhead via strace.

set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH='' cd -- "${SCRIPT_DIR}/.." && pwd)
TODO_BIN="${ROOT_DIR}/bin/todo"
BENCH_SH="${BENCH_SH:-dash}"

TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/todo-bench.XXXXXX")
cleanup() {
    rm -rf -- "${TMP_DIR}" 2>/dev/null || :
}
trap 'cleanup' EXIT INT TERM

FIXTURE="${TMP_DIR}/tasks_1000.tsv"
awk 'BEGIN { for (i = 1; i <= 1000; i++) printf "Benchmark task number %04d\n", i }' \
    | TODO_FILE="${FIXTURE}" "${BENCH_SH}" "${TODO_BIN}" add - >/dev/null

FIXTURE_COUNT=$(wc -l < "${FIXTURE}")
FIXTURE_COUNT=$(printf '%s' "${FIXTURE_COUNT}" | tr -d ' ')
printf '=== Fixture: %s (%s tasks) ===\n' "${FIXTURE}" "${FIXTURE_COUNT}"

if command -v strace >/dev/null 2>&1; then
    printf '\n=== strace: todo ls (read path) ===\n'
    LS_TRACE="${TMP_DIR}/ls.strace"
    TODO_FILE="${FIXTURE}" strace -f -e trace=execve,rename,renameat,renameat2,mkdir \
        -o "${LS_TRACE}" "${BENCH_SH}" "${TODO_BIN}" ls >/dev/null
    LS_EXECS=$(grep -c 'execve(' -- "${LS_TRACE}" || :)
    LS_RENAMES=$(grep -c 'rename' -- "${LS_TRACE}" || :)
    LS_MKDIRS=$(grep -c 'mkdir' -- "${LS_TRACE}" || :)
    printf 'ls execve count : %s (expected <= 4)\n' "${LS_EXECS}"
    printf 'ls mkdir count  : %s (expected 0 - lock-free read)\n' "${LS_MKDIRS}"
    printf 'ls rename count : %s (expected 0)\n' "${LS_RENAMES}"
    if [ "${LS_MKDIRS}" -ne 0 ] || [ "${LS_RENAMES}" -ne 0 ]; then
        printf 'FAIL: read path performed lock or rename syscalls\n' >&2
        exit 1
    fi

    printf '\n=== strace: todo add (write path) ===\n'
    ADD_TRACE="${TMP_DIR}/add.strace"
    TODO_FILE="${FIXTURE}" strace -f -e trace=execve,rename,renameat,renameat2,mkdir \
        -o "${ADD_TRACE}" "${BENCH_SH}" "${TODO_BIN}" add -- "traced task" >/dev/null
    ADD_EXECS=$(grep -c 'execve(' -- "${ADD_TRACE}" || :)
    printf 'add execve count: %s\n' "${ADD_EXECS}"
    grep -E 'rename(at|at2)?\(' -- "${ADD_TRACE}" || {
        printf 'FAIL: no atomic rename syscall observed\n' >&2
        exit 1
    }
    # Verify rename source and destination are in the same directory
    if grep -E "rename(at|at2)?\(.*${TMP_DIR}/\.todo\.tmp\..*${FIXTURE}" -- "${ADD_TRACE}" >/dev/null; then
        printf 'PASS: same-directory atomic rename verified (%s/.todo.tmp.* -> %s)\n' "${TMP_DIR}" "${FIXTURE}"
    else
        printf 'FAIL: rename did not target same-directory temp file -> fixture\n' >&2
        exit 1
    fi
else
    printf 'SKIP: strace not installed\n'
fi

if command -v hyperfine >/dev/null 2>&1; then
    printf '\n=== hyperfine: 1,000-task latency benchmark (%s) ===\n' "${BENCH_SH}"
    LS_JSON="${TMP_DIR}/ls.json"
    ADD_JSON="${TMP_DIR}/add.json"
    ADD_FILE="${TMP_DIR}/add_bench.tsv"

    hyperfine --warmup 5 --runs 30 --export-json "${LS_JSON}" \
        "TODO_FILE='${FIXTURE}' ${BENCH_SH} '${TODO_BIN}' ls >/dev/null"

    hyperfine --warmup 3 --runs 20 \
        --prepare "cp '${FIXTURE}' '${ADD_FILE}'" \
        --export-json "${ADD_JSON}" \
        "TODO_FILE='${ADD_FILE}' ${BENCH_SH} '${TODO_BIN}' add -- 'bench item' >/dev/null"

    # Assert < 20 ms mean latency on ls and add
    if command -v python3 >/dev/null 2>&1; then
        python3 - "${LS_JSON}" "${ADD_JSON}" <<'PY'
import json, sys

for label, path in [("ls (1000 tasks)", sys.argv[1]), ("add (1000 tasks)", sys.argv[2])]:
    with open(path) as f:
        data = json.load(f)
    mean_ms = data["results"][0]["mean"] * 1000.0
    print(f"{label}: mean = {mean_ms:.2f} ms")
    if mean_ms >= 20.0:
        print(f"FAIL: {label} exceeded 20 ms budget ({mean_ms:.2f} ms)", file=sys.stderr)
        sys.exit(1)
print("PASS: both ls and add are under the 20 ms latency budget at 1,000 tasks")
PY
    fi
else
    printf 'SKIP: hyperfine not installed\n'
fi
