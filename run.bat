@echo off
rem Double-click to start. The first run sets up a private Python environment.
cd /d "%~dp0"
if not exist .venv (
    python -m venv .venv || goto :error
)
call .venv\Scripts\activate.bat
python -m pip install -q -r requirements.txt || goto :error
python -m streamlit run app.py
goto :eof
:error
echo.
echo Setup failed. Check that Python is installed and "Add python.exe to PATH" was ticked.
pause
