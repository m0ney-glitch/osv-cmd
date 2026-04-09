@echo off
echo ========================================
echo  OSV Command Center - Local
echo ========================================
echo.

:: Install/update requirements
echo Checking dependencies...
pip install -q -r requirements.txt
if %errorlevel% neq 0 (
    echo.
    echo ERROR: Failed to install requirements. Make sure Python and pip are installed.
    pause
    exit /b 1
)
echo Dependencies OK.
echo.

:: Admin user is auto-created on startup if database is empty
:: (no need to run seed.py - main.py handles it)

echo Starting OSV Command Center...
echo.
echo   URL:      http://localhost:8000/cmd/login
echo   Login:    m0ney-glitch
echo   Password: g0ldmin3
echo   Recovery: offshore virtual money glitch
echo.
echo Press Ctrl+C to stop.
echo ========================================
echo.

uvicorn app.main:app --reload --port 8000
pause
