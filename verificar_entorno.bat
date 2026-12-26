@echo off
setlocal
cd /d "%~dp0"

rem --- Buscar el Python que usa la app de escritorio ---
set "PY="
set "PYARG="

if exist "%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe" set "PY=%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe"

if not defined PY (
  for /f "delims=" %%i in ('where python 2^>nul') do if not defined PY set "PY=%%i"
)

if not defined PY (
  where py >nul 2>&1
  if not errorlevel 1 (
    set "PY=py"
    set "PYARG=-3"
  )
)

if not defined PY (
  echo.
  echo No encontre Python.
  echo Instala Python 3.12 o 3.14 desde https://www.python.org/downloads/
  echo Marca la casilla "Add python.exe to PATH" al instalar.
  echo.
  pause
  exit /b 1
)

"%PY%" %PYARG% verificar_entorno.py %*
set "CODIGO=%ERRORLEVEL%"

echo.
pause
exit /b %CODIGO%
