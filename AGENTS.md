# AGENTS.md

## Environment — Python interpreter (READ BEFORE RUNNING COMMANDS)

**The `python` / `pyenv` on PATH may not work as expected.** The default `python`
on PATH resolves to an unrelated hermes venv (3.11.15, no project deps), so
bare `python`, `pytest`, or `pyenv` invocations can fail or run the wrong
interpreter.

**Always use the pinned project interpreter from `start.bat`:**

```
C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe
```

Concretely:

```powershell
# Run a test file
& "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest tests/test_core/test_image_ops.py -x -q

# Run the full suite (baseline at Phase 5 close: 552 passed, 0 failed)
& "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest -q
```

`start.bat` (repo root) pins the same interpreter and launches the app:
`"C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m manga_ai_studio`.

If the pinned path ever breaks, check `start.bat` for the current interpreter
and update this note.

## Testing policy (2026-11-06 — headless suite, tiered runs, parallel cap)

The suite runs HEADLESS: `tests/conftest.py` sets `QT_QPA_PLATFORM=offscreen`
plus `QT_QPA_FONTDIR` (the offscreen font database is empty otherwise) and Qt's
in-process clipboard — **no windows map on the desktop while tests run**, and
the old clipboard/COM flake family is gone. 8 tests carry
`@pytest.mark.needs_real_platform` (Windows `.ttc` system fonts the offscreen
freetype DB cannot load, and rasterizer-fidelity pixel pins); they SKIP
offscreen and run only in an onscreen validation pass:

```powershell
$env:QT_QPA_PLATFORM = "windows"; & "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest -q
```

Tiered runs — do NOT run the full suite for small changes:

1. **Iteration:** run ONLY the touched test files.
2. **Task close:** the full suite ONCE, in the parallel form below.

```powershell
# touched files (iteration)
& "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest tests/test_gui_curves_dialog.py -q

# full suite at task close — headless, 2 workers
& "C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m pytest -q -n 2 --dist loadfile
```

**NEVER pass `-n auto`** — this machine reports 20 logical cores, and 20
simultaneous Qt+numpy+cv2 worker processes OOM'd it (2026-11-06). Cap at
`-n 2` (raise only while watching commit charge in Task Manager, never
beyond `-n 4`). Requires `pytest-xdist` (installed in the pinned env).

Current baseline: 1702 collected, 9 skipped offscreen. The ledger rows in
`.planning/STATE.md` are the source of truth for counts, not this file.
