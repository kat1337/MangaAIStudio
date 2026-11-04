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
