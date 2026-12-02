@echo off
rem hermes venv shadows python on PATH; pin the project interpreter explicitly
"C:\Users\Stella\.pyenv\pyenv-win\versions\3.14.2\python.exe" -m manga_ai_studio.tools.import_masks %*
