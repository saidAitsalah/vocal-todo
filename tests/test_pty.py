#!/usr/bin/env python3
"""
Real PTY vs. pipe oracle tests for bin/todo.

Verifies:
1. Real PTY output renders human columns ([ ] / [x]) and ANSI colors by default.
2. Real PTY output with NO_COLOR=1 contains zero ESC (0x1b) bytes.
3. Real PTY output with TERM=dumb contains zero ESC (0x1b) bytes.
4. Hostile ANSI/OSC escape sequences inside task text are neutralized on TTY.
5. Piped output contains zero ESC bytes and strictly 5 tab-separated fields.
6. `todo ls | head -n 1` on 1,000 tasks terminates cleanly with zero stderr.
"""

import os
import pty
import select
import shutil
import subprocess
import sys
import tempfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODO_BIN = os.path.join(ROOT_DIR, "bin", "todo")
TEST_SH = os.environ.get("TEST_SH", "/bin/sh")


def run_in_pty(args, env):
    """Run command attached to a real pseudo-terminal and return (rc, bytes)."""
    master_fd, slave_fd = pty.openpty()
    try:
        proc = subprocess.Popen(
            [TEST_SH, TODO_BIN] + args,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=subprocess.PIPE,
            env=env,
            close_fds=True,
        )
        os.close(slave_fd)
        slave_fd = -1

        chunks = []
        while True:
            r, _, _ = select.select([master_fd], [], [], 0.2)
            if master_fd in r:
                try:
                    data = os.read(master_fd, 4096)
                    if not data:
                        break
                    chunks.append(data)
                except OSError:
                    break
            elif proc.poll() is not None:
                # Drain any remaining bytes
                while True:
                    r2, _, _ = select.select([master_fd], [], [], 0.05)
                    if master_fd not in r2:
                        break
                    try:
                        data = os.read(master_fd, 4096)
                        if not data:
                            break
                        chunks.append(data)
                    except OSError:
                        break
                break

        stderr = proc.stderr.read()
        rc = proc.wait()
        return rc, b"".join(chunks), stderr
    finally:
        if slave_fd >= 0:
            os.close(slave_fd)
        os.close(master_fd)


def main():
    tmpdir = tempfile.mkdtemp(prefix="todo-pty-")
    try:
        todo_file = os.path.join(tmpdir, "tasks.tsv")
        base_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "TODO_FILE": todo_file,
            "TERM": "xterm-256color",
        }

        # Add an open task, a done task, and a hostile ESC-injection task.
        r1 = subprocess.run(
            [TEST_SH, TODO_BIN, "add", "--", "Normal open task"],
            env=base_env,
            capture_output=True,
            text=True,
            check=True,
        )
        id1 = r1.stdout.strip()

        r2 = subprocess.run(
            [TEST_SH, TODO_BIN, "add", "--", "Completed task"],
            env=base_env,
            capture_output=True,
            text=True,
            check=True,
        )
        id2 = r2.stdout.strip()
        subprocess.run(
            [TEST_SH, TODO_BIN, "done", "--", id2],
            env=base_env,
            check=True,
        )

        hostile = "evil \x1b]52;c;cHduZWQ=\x07 payload"
        r3 = subprocess.run(
            [TEST_SH, TODO_BIN, "add", "--", hostile],
            env=base_env,
            capture_output=True,
            text=True,
            check=True,
        )
        id3 = r3.stdout.strip()

        # 1. Real PTY with color enabled
        rc, out_color, err_color = run_in_pty(["ls", "-a"], base_env)
        assert rc == 0, f"PTY color rc={rc}, err={err_color}"
        assert err_color == b"", f"Unexpected stderr: {err_color}"
        assert b"\x1b[" in out_color, "Expected ANSI colors on real PTY"
        assert b"[ ]" in out_color and b"[x]" in out_color, "Expected human checkboxes on PTY"
        assert b"\x1b]52;" not in out_color, "Hostile OSC 52 escape leaked to PTY!"
        assert b"\\x1b]52;" in out_color, "Expected hostile ESC byte rendered as \\x1b"
        print("PASS: real PTY formats human output with color and blocks ESC injection")

        # 2. Real PTY with NO_COLOR=1
        env_nocolor = dict(base_env, NO_COLOR="1")
        rc, out_nc, err_nc = run_in_pty(["ls", "-a"], env_nocolor)
        assert rc == 0 and err_nc == b""
        assert b"\x1b" not in out_nc, f"NO_COLOR=1 emitted ESC bytes: {out_nc!r}"
        assert b"[ ]" in out_nc and b"[x]" in out_nc
        print("PASS: real PTY with NO_COLOR=1 emits zero ESC bytes")

        # 3. Real PTY with TERM=dumb
        env_dumb = dict(base_env, TERM="dumb")
        rc, out_dumb, err_dumb = run_in_pty(["ls", "-a"], env_dumb)
        assert rc == 0 and err_dumb == b""
        assert b"\x1b" not in out_dumb, f"TERM=dumb emitted ESC bytes: {out_dumb!r}"
        print("PASS: real PTY with TERM=dumb emits zero ESC bytes")

        # 4. Piped output (non-TTY): zero ESC bytes, exact 5-field TSV
        #    (Test with clean tasks so raw task text itself has no ESC.)
        pipe_file = os.path.join(tmpdir, "pipe.tsv")
        pipe_env = dict(base_env, TODO_FILE=pipe_file)
        bulk = "".join(f"Task {i}\n" for i in range(1, 1001))
        subprocess.run(
            [TEST_SH, TODO_BIN, "add", "-"],
            input=bulk,
            env=pipe_env,
            capture_output=True,
            text=True,
            check=True,
        )
        p_ls = subprocess.run(
            [TEST_SH, TODO_BIN, "ls"],
            env=pipe_env,
            capture_output=True,
            check=True,
        )
        assert p_ls.stderr == b""
        assert b"\x1b" not in p_ls.stdout, "Piped stdout emitted ANSI escapes!"
        lines = p_ls.stdout.decode("utf-8").splitlines()
        assert len(lines) == 1000, f"Expected 1000 lines, got {len(lines)}"
        assert all(len(line.split("\t")) == 5 for line in lines)
        print("PASS: piped ls on 1,000 tasks has zero ESC bytes and strict 5-field TSV")

        # 5. SIGPIPE: `todo ls | head -n 1` on 1,000 tasks -> clean exit, zero stderr
        sigpipe_cmd = f'"{TEST_SH}" "{TODO_BIN}" ls | head -n 1'
        p_head = subprocess.run(
            ["/bin/sh", "-c", sigpipe_cmd],
            env=pipe_env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert p_head.stderr == "", f"SIGPIPE leaked stderr: {p_head.stderr!r}"
        assert len(p_head.stdout.splitlines()) == 1
        assert len(p_head.stdout.strip().split("\t")) == 5
        print("PASS: todo ls | head -n 1 on 1,000 tasks exits cleanly with zero stderr")

        print(f"\nAll PTY/pipe oracle tests passed ({id1}, {id2}, {id3}).")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    main()
