# `todo(1)` — Specification & Contract Reference

Minimalist, atomic, strict POSIX `sh` to-do CLI.

## 1. On-Disk Record Grammar

File properties:
- **Encoding:** UTF-8 (binary-safe pass-through under `LC_ALL=C`).
- **Line endings:** LF (`0x0A`) terminated; files missing a trailing LF are read safely and healed on next write.
- **Permissions:** `0600` (enforced from creation via `umask 077`).
- **Hand-edit resilience:** Blank lines and `#` comment lines are ignored by `ls` and preserved verbatim by `add`, `done`, and `rm`.

Formal ABNF-style grammar:

```abnf
file      = *( record / comment / blank )
comment   = "#" *OCTET LF
blank     = *( SP / HTAB ) LF
record    = id HTAB status HTAB created HTAB completed HTAB text LF

id        = 1*( ALPHA / DIGIT / "." / "_" / "-" )  ; generated: 6 lower hex [0-9a-f]{6}
status    = "open" / "done"
created   = YYYY-MM-DD "T" HH:MM:SS "Z"
completed = "-" / ( YYYY-MM-DD "T" HH:MM:SS "Z" )
text      = 1*( SAFE-UTF8 / esc-seq )
esc-seq   = "\\" / "\t" / "\n" / "\r"
```

### Escaping Rules (`text`, Field 5)

| Raw byte | Stored sequence | Purpose |
| :--- | :--- | :--- |
| `\` (`0x5C`) | `\\` | Escape prefix |
| TAB (`0x09`) | `\t` | Preserves 5-column TSV invariant |
| LF (`0x0A`) | `\n` | Preserves single-line-per-task invariant |
| CR (`0x0D`) | `\r` | Prevents terminal/line-ending corruption |

All other bytes (spaces, quotes, `$()`, backticks, globs, leading `-`, multibyte UTF-8) are stored verbatim. On TTY output, C0/DEL control bytes (including `0x1B` ESC) in task text are rendered as `\xHH` to prevent terminal escape injection.

---

## 2. CLI & I/O Contract

```text
todo [-f file] [ls [-o|-d|-a]]
todo [-f file] add [--] <text...>
todo [-f file] add -
todo [-f file] whisper [options]
todo [-f file] done [--] <id-prefix...>
todo [-f file] rm [--] <id-prefix...>
todo -h | --help
todo -V | --version
```

### Stream & TTY Semantics
- **Piped stdout (`! [ -t 1 ]`):**
  - `ls` emits exact canonical 5-field TSV (`id\tstatus\tcreated\tcompleted\tescaped_text\n`), zero ANSI escapes.
  - `add` emits generated ID(s), one per line.
  - `done` and `rm` are silent on stdout.
- **Interactive TTY (`[ -t 1 ]`):**
  - `ls` renders fixed-width aligned columns (`<id>  [ ]/[x]  <YYYY-MM-DD>  <display_text>`) with subtle ANSI color unless `NO_COLOR` is non-empty or `TERM=dumb`.
- **Errors & diagnostics:** Always written to `stderr`, never `stdout`.
- **`SIGPIPE`:** Default OS disposition (`trap - PIPE`), so `todo ls | head -n 1` terminates silently without stderr diagnostics.

### Environment Variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `TODO_FILE` | *(unset)* | Explicit task file path (beats `XDG_DATA_HOME`, beaten by `-f`) |
| `XDG_DATA_HOME` | `$HOME/.local/share` | XDG base dir (`$XDG_DATA_HOME/todo/tasks.tsv`) |
| `NO_COLOR` | *(unset)* | Non-empty value disables ANSI colors on TTY (`no-color.org`) |
| `TERM` | *(unset)* | `dumb` disables ANSI colors on TTY |
| `TODO_LOCK_TIMEOUT` | `10` | Seconds to wait for lock before exiting `75` |
| `TODO_LOCK_STALE` | `30` | Seconds before an unresponsive lock is eligible for reclamation |
| `TODO_WHISPER_ENGINE` | `auto` | Whisper backend (`auto`, `faster-whisper`, `whisper`, `cli`, `api`, `cmd`) |
| `TODO_WHISPER_MODEL` | `base` | Whisper model name (e.g. `tiny`, `base`, `small`, `whisper-1`) |
| `TODO_WHISPER_LANG` | *(auto)* | Optional ISO-639-1 language hint for Whisper (e.g. `en`, `fr`) |
| `TODO_WHISPER_API_KEY` | *(unset)* | API key for Whisper HTTP API (falls back to `OPENAI_API_KEY`) |
| `TODO_WHISPER_API_URL` | OpenAI URL | Override Whisper HTTP transcription endpoint |
| `TODO_WHISPER_CMD` | *(unset)* | Custom transcription command template (`{file}`, `{model}`, `{lang}`) |

### Exit Codes

| Code | Constant | Meaning |
| :---: | :--- | :--- |
| `0` | `EX_OK` | Success |
| `64` | `EX_USAGE` | Unknown option/command, missing/empty argument, invalid timeout |
| `65` | `EX_DATAERR` | Malformed task record or ambiguous ID prefix |
| `66` | `EX_NOINPUT` | Requested task ID prefix not found |
| `73` | `EX_CANTCREAT` | Cannot create/read/write directory, task file, lock, or temp file |
| `75` | `EX_TEMPFAIL` | Lock acquisition timed out under contention |

---

## 3. Durability & Concurrency Guarantees

1. **Atomic commits:** Every write creates a sibling temp file in the target directory via POSIX noclobber (`(set -C; : > tmp)` → `O_CREAT|O_EXCL`) under `umask 077` (mode `0600`), writes the complete validated file, checks exit status, and commits via `mv -f` (`rename(2)` on the same filesystem).
2. **All-or-nothing multi-ID mutations:** `done` and `rm` resolve every requested ID prefix before writing. Any missing or ambiguous prefix aborts with zero changes.
3. **TOCTOU-safe locking:** Writers serialize on atomic `mkdir` (`<dir>/.<base>.lock`) storing owner `pid` + UTC epoch. Stale reclamation acquires a sibling `.reclaim` lock and re-verifies staleness before removing the stale lockdir, preventing double-reclaim races.
4. **Signal propagation:** `INT`, `TERM`, and `HUP` traps clean up owned temp files and locks, reset the trap, and re-raise the signal so parent shells observe `WIFSIGNALED`.
5. **Lock-free readers:** Because writers commit via `rename(2)`, `todo ls` never locks and always sees a complete snapshot.

---

## 4. Unix Pipeline Examples

```sh
# Capture ID on creation
id=$(todo add -- "Verify rename(2) atomicity")

# Batch atomic import from stdin
printf 'Buy milk\nShip v1.0\n' | todo add -

# Search with grep (field 5 or whole record)
todo ls -a | grep -i "atomic"

# Interactive multi-select complete with fzf + xargs
todo ls | fzf -m | cut -f1 | xargs -r todo done --

# Status summary with awk
todo ls -a | awk -F '\t' '{c[$2]++} END {for (k in c) printf "%-6s %d\n", k, c[k]}'

# Direct manual editing + git versioning
"$EDITOR" "${TODO_FILE:-${XDG_DATA_HOME:-$HOME/.local/share}/todo/tasks.tsv}"
```
