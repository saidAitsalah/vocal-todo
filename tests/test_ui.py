#!/usr/bin/env python3
"""
Tests for bin/todo-ui:
  1. Backend bridge round-trip (Windows & POSIX) delegating strictly to bin/todo.
  2. UIState navigation, filter tabs, add, done, confirm-rm, and NO_COLOR / ESC defense.
  3. Line-mode fallback REPL end-to-end test.
  4. Real POSIX PTY end-to-end keystroke test (Linux/macOS): drives fullscreen TUI
     with real keystrokes ('a', typing, Enter, Space, 'q') and verifies on-disk TSV.
"""

import importlib.machinery
import importlib.util
import os
import select
import shutil
import subprocess
import sys
import tempfile
import time

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_PATH = os.path.join(ROOT_DIR, "bin", "todo-ui")


def load_ui_module():
    loader = importlib.machinery.SourceFileLoader("todo_ui", UI_PATH)
    spec = importlib.util.spec_from_loader("todo_ui", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["todo_ui"] = mod
    loader.exec_module(mod)
    return mod


def test_state_and_backend(mod):
    tmpdir = tempfile.mkdtemp(prefix="todo-ui-test-")
    try:
        task_file = os.path.join(tmpdir, "tasks.tsv")
        backend = mod.TodoBackend(file_override=task_file)
        state = mod.UIState(backend=backend, use_color=False)

        # Starts empty
        assert state.visible_tasks() == []
        frame0 = state.render(80, 24)
        assert "No open tasks" in frame0
        assert "\x1b[36m" not in frame0, "NO_COLOR frame must not emit color SGR codes"

        # Add via keystrokes ('a', type text with special chars, ENTER)
        state.handle_key("a")
        assert state.mode == "add"
        for ch in "Fix \\path & 'quotes'":
            state.handle_key(ch)
        state.handle_key("ENTER")
        assert state.mode == "normal"
        assert len(state.visible_tasks()) == 1
        t1 = state.selected_task()
        assert t1 is not None
        assert t1.display_text == "Fix \\path & 'quotes'"

        # Add a second task containing a hostile ESC sequence via backend directly
        tid2, err = backend.add("hostile \x1b]52;c;evil\x07 text")
        assert err is None and tid2 is not None
        state.reload()
        assert len(state.visible_tasks()) == 2
        frame = state.render(100, 24)
        assert "\x1b]52;" not in frame, "Hostile OSC 52 escape leaked into UI render!"
        assert "\\x1b]52;" in frame

        # Navigate down and complete task 2
        state.handle_key("j")
        assert state.selected_task().id == tid2
        state.handle_key(" ")
        assert len(state.visible_tasks()) == 1  # open view now has 1
        state.handle_key("2")  # done view
        assert state.filter_mode == "done"
        assert len(state.visible_tasks()) == 1
        assert state.selected_task().id == tid2

        # Delete confirmation: cancel first ('n'), then confirm ('y')
        state.handle_key("x")
        assert state.mode == "confirm_rm"
        state.handle_key("n")
        assert state.mode == "normal"
        assert len(state.visible_tasks()) == 1

        state.handle_key("x")
        state.handle_key("y")
        assert len(state.visible_tasks()) == 0

        # Switch to 'all' view via Tab -> 1 remaining open task
        state.handle_key("TAB")
        assert state.filter_mode == "all"
        assert len(state.visible_tasks()) == 1

        # Quit key
        state.handle_key("q")
        assert state.should_quit is True
        print("PASS: UIState + TodoBackend integration (add, done, confirm-rm, filters, ESC defense)")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_voice_mode(mod):
    class FakeVoiceController:
        def __init__(self, result="Buy milk by voice", fail_start=False):
            self.result = result
            self.fail_start = fail_start
            self.started = 0
            self.cancelled = 0
            self.stopped = 0

        def start_recording(self):
            if self.fail_start:
                raise RuntimeError("No Whisper engine available.")
            self.started += 1

        def cancel_recording(self):
            self.cancelled += 1

        def stop_and_transcribe(self):
            self.stopped += 1
            return self.result

    tmpdir = tempfile.mkdtemp(prefix="todo-ui-voice-")
    try:
        task_file = os.path.join(tmpdir, "tasks.tsv")
        backend = mod.TodoBackend(file_override=task_file)

        # 1. Start voice recording then cancel with ESC
        vc = FakeVoiceController(result="Voice task")
        state = mod.UIState(backend=backend, use_color=False, voice_controller=vc)
        state.handle_key("v")
        assert state.mode == "voice_rec"
        assert vc.started == 1
        rec_frame = state.render(80, 24)
        assert "[REC]" in rec_frame
        state.handle_key("ESC")
        assert state.mode == "normal"
        assert vc.cancelled == 1

        # 2. Record, stop with ENTER -> transitions to add> prefilled with transcription -> save with ENTER
        flushed = [0]
        state.on_before_transcribe = lambda: flushed.__setitem__(0, flushed[0] + 1)
        state.handle_key("v")
        assert state.mode == "voice_rec"
        state.handle_key("ENTER")
        assert flushed[0] == 1
        assert vc.stopped == 1
        assert state.mode == "add"
        assert state.input_buf == "Voice task"
        # User can tweak text before saving
        state.handle_key("!")
        state.handle_key("ENTER")
        assert state.mode == "normal"
        vis = state.visible_tasks()
        assert len(vis) == 1
        assert vis[0].display_text == "Voice task!"

        # 3. Engine unavailable error is surfaced cleanly without crashing
        bad_vc = FakeVoiceController(fail_start=True)
        state2 = mod.UIState(backend=backend, use_color=False, voice_controller=bad_vc)
        state2.handle_key("v")
        assert state2.mode == "normal"
        assert state2.status_is_err is True
        assert "No Whisper engine available" in state2.status_msg
        print("PASS: UIState voice (Whisper) mode (record, cancel, transcribe->edit->save, errors)")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_line_mode_repl():
    tmpdir = tempfile.mkdtemp(prefix="todo-ui-repl-")
    try:
        task_file = os.path.join(tmpdir, "tasks.tsv")
        proc = subprocess.run(
            [sys.executable, UI_PATH, "-f", task_file, "--line"],
            input="a Buy coffee\nall\nq\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        assert "added " in proc.stdout
        assert "Buy coffee" in proc.stdout
        print("PASS: todo-ui --line fallback REPL works end-to-end")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_posix_pty_end_to_end():
    if os.name == "nt":
        print("SKIP: POSIX PTY keystroke test (runs on Linux/macOS)")
        return
    import pty

    tmpdir = tempfile.mkdtemp(prefix="todo-ui-pty-")
    try:
        task_file = os.path.join(tmpdir, "tasks.tsv")
        env = dict(os.environ, TODO_FILE=task_file, TERM="xterm-256color")
        master_fd, slave_fd = pty.openpty()
        try:
            proc = subprocess.Popen(
                [sys.executable, UI_PATH],
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=subprocess.PIPE,
                env=env,
                close_fds=True,
            )
            os.close(slave_fd)
            slave_fd = -1

            def drain(wait_s=0.15):
                chunks = []
                deadline = time.time() + wait_s
                while time.time() < deadline:
                    r, _, _ = select.select([master_fd], [], [], 0.03)
                    if master_fd in r:
                        try:
                            data = os.read(master_fd, 4096)
                            if not data:
                                break
                            chunks.append(data)
                        except OSError:
                            break
                return b"".join(chunks)

            init_out = drain(0.3)
            assert b"todo" in init_out

            # Add a task interactively: 'a', "Ship TUI", Enter
            os.write(master_fd, b"aShip TUI\r")
            after_add = drain(0.35)
            assert b"Ship TUI" in after_add

            # Mark it done with Space, then quit with 'q'
            os.write(master_fd, b" ")
            drain(0.3)
            os.write(master_fd, b"q")
            drain(0.2)

            rc = proc.wait(timeout=5)
            err = proc.stderr.read()
            assert rc == 0, f"TUI exited {rc}, stderr={err!r}"
            assert err == b"", f"Unexpected stderr: {err!r}"
        finally:
            if slave_fd >= 0:
                os.close(slave_fd)
            os.close(master_fd)

        # Verify on-disk TSV persisted atomically as 'done'
        with open(task_file, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
        assert len(lines) == 1
        fields = lines[0].split("\t")
        assert len(fields) == 5
        assert fields[1] == "done"
        assert fields[4] == "Ship TUI"
        print("PASS: real POSIX PTY end-to-end keystroke session persisted atomically")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def main():
    mod = load_ui_module()
    test_state_and_backend(mod)
    test_voice_mode(mod)
    test_line_mode_repl()
    test_posix_pty_end_to_end()
    print("\nAll todo-ui tests passed.")


if __name__ == "__main__":
    main()
