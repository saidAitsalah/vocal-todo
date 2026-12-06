#!/usr/bin/env python3
"""
Tests for bin/todo-whisper and `todo whisper` CLI integration:
  1. Transcription cleaning & multi-task splitting (--split).
  2. Pure-Python WAV loading, stereo->mono downmix, and 44.1kHz->16kHz resampling (no ffmpeg).
  3. Custom command engine (`cmd`) with paths containing spaces.
  4. OpenAI-compatible Whisper HTTP API engine (`api`) via local mock HTTP server.
  5. End-to-end CLI flow (`bin/todo-whisper` and `bin/todo whisper`):
     --audio, --dry-run, --yes, --split, error codes, and on-disk TSV persistence.
"""

import http.server
import importlib.machinery
import importlib.util
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import wave

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WHISPER_PATH = os.path.join(ROOT_DIR, "bin", "todo-whisper")
TODO_BIN = os.path.join(ROOT_DIR, "bin", "todo")


def load_whisper_module():
    loader = importlib.machinery.SourceFileLoader("todo_whisper_test", WHISPER_PATH)
    spec = importlib.util.spec_from_loader("todo_whisper_test", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["todo_whisper_test"] = mod
    loader.exec_module(mod)
    return mod


def write_test_wav(path: str, sample_rate: int = 16000, channels: int = 1, frames: int = 1600) -> None:
    with wave.open(path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        samples = []
        for i in range(frames):
            val = int(10000 * ((i % 20) / 20.0 - 0.5))
            for _ in range(channels):
                samples.append(val)
        wf.writeframes(struct.pack("<" + "h" * len(samples), *samples))


def test_clean_and_split(mod):
    assert mod.clean_transcription("  [BLANK_AUDIO]  ") == ""
    assert mod.clean_transcription("(silence)") == ""
    assert mod.clean_transcription("   Acheter du pain  \n") == "Acheter du pain"

    single = mod.split_tasks("Buy milk.\nCall dentist.", split_mode=False)
    assert single == ["Buy milk. Call dentist."], f"unexpected single: {single}"

    multi = mod.split_tasks(
        "- Buy milk.\n- Call dentist! Finish report; walk dog.",
        split_mode=True,
    )
    assert multi == ["Buy milk", "Call dentist!", "Finish report", "walk dog"], f"unexpected multi: {multi}"
    print("PASS: transcription cleaning and --split multi-task parsing")


def test_wav_loader(mod):
    tmpdir = tempfile.mkdtemp(prefix="todo-whisper-wav-")
    try:
        wav16 = os.path.join(tmpdir, "mono16.wav")
        write_test_wav(wav16, sample_rate=16000, channels=1, frames=1600)
        arr16 = mod.load_wav_float32_16k(wav16)
        assert arr16.shape == (1600,), f"expected (1600,), got {arr16.shape}"
        assert str(arr16.dtype) == "float32"

        wav44 = os.path.join(tmpdir, "stereo44.wav")
        write_test_wav(wav44, sample_rate=44100, channels=2, frames=4410)  # 0.1s
        arr_resamp = mod.load_wav_float32_16k(wav44)
        assert abs(len(arr_resamp) - 1600) <= 2, f"expected ~1600 frames, got {len(arr_resamp)}"
        assert str(arr_resamp.dtype) == "float32"
        print("PASS: WAV float32 loader (mono 16kHz + stereo 44.1kHz resampling, no ffmpeg)")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_api_engine_mock_server(mod):
    captured = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            captured["auth"] = self.headers.get("Authorization")
            captured["ctype"] = self.headers.get("Content-Type")
            captured["body"] = body
            resp = json.dumps({"text": "Préparer la démo Whisper"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, _format, *_args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    tmpdir = tempfile.mkdtemp(prefix="todo-whisper-api-")
    old_env = {
        k: os.environ.get(k)
        for k in ("TODO_WHISPER_API_KEY", "TODO_WHISPER_API_URL", "TODO_WHISPER_MODEL")
    }
    try:
        wav_path = os.path.join(tmpdir, "sample.wav")
        write_test_wav(wav_path)
        os.environ["TODO_WHISPER_API_KEY"] = "test-secret-key"
        os.environ["TODO_WHISPER_API_URL"] = f"http://127.0.0.1:{port}/v1/audio/transcriptions"
        os.environ.pop("TODO_WHISPER_MODEL", None)

        text, eng = mod.transcribe_audio(wav_path, model="base", language="fr", engine="api")
        assert eng == "api"
        assert text == "Préparer la démo Whisper"
        assert captured["auth"] == "Bearer test-secret-key"
        assert b'name="model"\r\n\r\nwhisper-1' in captured["body"]
        assert b'name="language"\r\n\r\nfr' in captured["body"]
        assert b'filename="sample.wav"' in captured["body"]
        print("PASS: OpenAI-compatible Whisper HTTP API multipart client")
    finally:
        server.shutdown()
        server.server_close()
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_cli_end_to_end(mod):
    tmpdir = tempfile.mkdtemp(prefix="todo-whisper-e2e-")
    try:
        spaced_dir = os.path.join(tmpdir, "dir with spaces")
        os.makedirs(spaced_dir)
        wav_path = os.path.join(spaced_dir, "voice note.wav")
        write_test_wav(wav_path)

        mock_script = os.path.join(spaced_dir, "fake_whisper.py")
        with open(mock_script, "w", encoding="utf-8") as f:
            f.write(
                "import os, sys\n"
                "assert os.path.isfile(sys.argv[1]), f'missing audio: {sys.argv[1]}'\n"
                "sys.stdout.buffer.write(os.environ['MOCK_TEXT'].encode('utf-8'))\n"
            )

        task_file = os.path.join(tmpdir, "tasks.tsv")
        env = dict(os.environ)
        env["TODO_WHISPER_ENGINE"] = "cmd"
        env["TODO_WHISPER_CMD"] = f'"{sys.executable}" "{mock_script}" "{{file}}"'

        # 1. --dry-run prints text and does NOT create task file
        env["MOCK_TEXT"] = "Review pull request"
        proc_dry = subprocess.run(
            [sys.executable, WHISPER_PATH, "-f", task_file, "--audio", wav_path, "--dry-run"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        assert proc_dry.stdout.strip() == "Review pull request"
        assert not os.path.exists(task_file), "--dry-run must not write task file"

        # 2. Single task via --yes
        proc_add = subprocess.run(
            [sys.executable, WHISPER_PATH, "-f", task_file, "--audio", wav_path, "-y"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        tid = proc_add.stdout.strip()
        assert len(tid) == 6, f"expected 6-char hex ID, got {tid!r}"

        # 3. Multi-task via --split
        env["MOCK_TEXT"] = "Buy coffee. Ship whisper command; write tests."
        proc_multi = subprocess.run(
            [sys.executable, WHISPER_PATH, "-f", task_file, "--audio", wav_path, "--split", "-y"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        ids = [ln.strip() for ln in proc_multi.stdout.splitlines() if ln.strip()]
        assert len(ids) == 3, f"expected 3 IDs, got {ids!r}"

        # Verify on-disk TSV has all 4 tasks
        with open(task_file, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
        assert len(lines) == 4, f"expected 4 TSV lines, got {len(lines)}"
        texts = [ln.split("\t")[4] for ln in lines]
        assert texts == [
            "Review pull request",
            "Buy coffee",
            "Ship whisper command",
            "write tests",
        ], f"unexpected texts: {texts}"

        # 4. Invoke through `bin/todo -f <file> whisper --audio ... -y`
        shell_exe, extra_bin_dir = mod.find_posix_shell()
        todo_env = dict(env)
        if os.name == "nt" and extra_bin_dir:
            todo_env["PATH"] = extra_bin_dir + os.pathsep + todo_env.get("PATH", "")
        todo_env["MOCK_TEXT"] = "Via bin/todo whisper"
        script_arg = mod.win_to_posix_path(TODO_BIN) if os.name == "nt" else TODO_BIN
        file_arg = mod.win_to_posix_path(task_file) if os.name == "nt" else task_file
        proc_via_todo = subprocess.run(
            [shell_exe, script_arg, "-f", file_arg, "whisper", "--audio", wav_path, "-y"],
            env=todo_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        assert len(proc_via_todo.stdout.strip()) == 6

        with open(task_file, "r", encoding="utf-8") as f:
            lines2 = f.read().splitlines()
        assert len(lines2) == 5
        assert lines2[-1].split("\t")[4] == "Via bin/todo whisper"
        print("PASS: end-to-end CLI (`todo whisper`, --audio, --dry-run, --split, atomic TSV)")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_faster_whisper_cuda_fallback(mod):
    """When device=auto picks CUDA but cublas/CUDA DLLs fail, fall back to CPU int8."""
    import types

    calls = []

    class FakeSegment:
        def __init__(self, text):
            self.text = text

    class FakeWhisperModel:
        def __init__(self, model_name, device="cpu", compute_type="int8"):
            calls.append((model_name, device, compute_type))
            self.device = device

        def transcribe(self, _audio, **_kwargs):
            if self.device == "cuda":
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
            return iter([FakeSegment("Buy milk")]), None

    fake_fw = types.SimpleNamespace(WhisperModel=FakeWhisperModel)
    fake_ct2 = types.SimpleNamespace(get_cuda_device_count=lambda: 1)

    old_fw = sys.modules.get("faster_whisper")
    old_ct2 = sys.modules.get("ctranslate2")
    old_dev = os.environ.pop("TODO_WHISPER_DEVICE", None)
    old_comp = os.environ.pop("TODO_WHISPER_COMPUTE_TYPE", None)

    tmpdir = tempfile.mkdtemp(prefix="todo-whisper-fw-")
    try:
        wav_path = os.path.join(tmpdir, "sample.wav")
        write_test_wav(wav_path)
        sys.modules["faster_whisper"] = fake_fw
        sys.modules["ctranslate2"] = fake_ct2

        text = mod._transcribe_faster_whisper(wav_path, "base", None)
        assert text == "Buy milk", f"unexpected text: {text!r}"
        assert calls == [("base", "cuda", "float16"), ("base", "cpu", "int8")], f"unexpected calls: {calls}"
        print("PASS: faster-whisper auto-falls back from missing CUDA DLLs to CPU int8")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
        for name, old in (("faster_whisper", old_fw), ("ctranslate2", old_ct2)):
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
        if old_dev is not None:
            os.environ["TODO_WHISPER_DEVICE"] = old_dev
        if old_comp is not None:
            os.environ["TODO_WHISPER_COMPUTE_TYPE"] = old_comp


def main():
    mod = load_whisper_module()
    test_clean_and_split(mod)
    test_wav_loader(mod)
    test_api_engine_mock_server(mod)
    test_faster_whisper_cuda_fallback(mod)
    test_cli_end_to_end(mod)
    print("\nAll todo-whisper tests passed.")


if __name__ == "__main__":
    main()
