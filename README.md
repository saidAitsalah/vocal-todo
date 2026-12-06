# `todo` — Minimalist POSIX Shell To-Do CLI

A tiny, strictly POSIX `sh` to-do CLI built for **durability, concurrency safety, and Unix composability** rather than feature sprawl.

## Layout

- `bin/todo` — Strict POSIX `sh` implementation (`add`, `ls`, `done`, `rm`, `whisper`)
- `bin/todo-whisper` — Voice-to-task helper powered by Whisper (local `faster-whisper`/`openai-whisper`/`whisper-cli`, OpenAI-compatible Whisper API, or custom command) backed strictly by `bin/todo add`
- `bin/todo-ui` — Minimalist interactive terminal UI backed strictly by `bin/todo` (Python 3 stdlib only, works on Windows Terminal/PowerShell and Linux/macOS TTYs)
- `todo.cmd` / `todo-ui.cmd` — Windows PowerShell/CMD launchers
- `docs/todo.1` — Unix `man(1)` page (`man ./docs/todo.1`)
- `docs/CONTRACT.md` — Formal grammar, CLI/I/O contract, exit codes, and pipeline idioms
- `tests/test_todo.sh` — Pure POSIX verification suite (adversarial inputs, concurrency stress, immutability, stale locks, symlinks)
- `tests/test_pty.py` — Real PTY vs. pipe oracle tests (ANSI freedom on pipes, `NO_COLOR=1`, TTY escape-injection defense, `SIGPIPE`)
- `tests/test_ui.py` — Interactive UI state machine, backend bridge, voice mode, and real PTY keystroke tests
- `tests/test_whisper.py` — Whisper voice command unit & end-to-end tests (WAV loader, API client, `--split`, `--dry-run`, `todo whisper`)
- `tests/bench_and_trace.sh` — `hyperfine` latency benchmarks (1,000 tasks) and `strace` syscall/atomicity verifier

## Interactive Terminal UI

Launch directly from PowerShell / Windows Terminal:

```powershell
.\todo-ui
```

Or on Linux / macOS / Git Bash:

```sh
./bin/todo-ui
```

Keybindings: `j`/`k` or arrows move · `a` add · `v` voice (Whisper) · `Enter`/`Space` complete · `x` remove (`y/N` confirm) · `1`/`2`/`3`/`Tab` open/done/all · `r` reload · `q` quit.

## Voice Tasks (`todo whisper`)

Record a task from your microphone and transcribe it with Whisper (all writes still go through `bin/todo add` for atomic durability):

```powershell
# Interactive voice capture (press Enter to stop, review/edit, then save)
.\todo whisper

# Fixed 5-second recording in French, add immediately without prompt
.\todo whisper -d 5 -l fr -y

# Dictate multiple tasks in one recording (split by sentence/newline)
.\todo whisper --split

# Transcribe an existing voice memo
.\todo whisper --audio memo.wav
```

Or press `v` inside `.\todo-ui` to dictate straight into the `add>` prompt.

### Whisper Backends (auto-detected)

1. **Local offline (recommended):** `pip install faster-whisper` (uses CPU `int8` or CUDA; no `ffmpeg` needed for WAV).
2. **OpenAI Whisper Python:** `pip install openai-whisper`.
3. **External CLI:** `whisper-cli` / `whisper-cpp` / `whisper` on `PATH`.
4. **OpenAI-compatible Whisper API (zero pip deps):** set `OPENAI_API_KEY` (or `TODO_WHISPER_API_KEY` + `TODO_WHISPER_API_URL`).
5. **Custom command:** set `TODO_WHISPER_CMD` (supports `{file}`, `{model}`, `{lang}` placeholders).

On Windows, microphone capture works out of the box using built-in WinMM (or `sounddevice` if installed). On Linux/macOS, it uses `sounddevice`, `arecord`, `rec` (SoX), or `ffmpeg`.

## Verification Commands

```sh
# 1. Static analysis (strict POSIX + all optional checks)
shellcheck -s sh -o all bin/todo tests/test_todo.sh tests/bench_and_trace.sh

# 2. Run behavioral, adversarial, concurrency, and immutability suite under clean env
env -i PATH="/usr/bin:/bin" dash tests/test_todo.sh
env -i PATH="/usr/bin:/bin" bash tests/test_todo.sh

# 3. Real PTY vs. pipe, interactive UI, and Whisper voice tests
python3 tests/test_pty.py
python3 tests/test_ui.py
python3 tests/test_whisper.py

# 4. Latency (<20 ms at 1,000 tasks) and syscall (same-dir atomic rename) checks
sh tests/bench_and_trace.sh
```
