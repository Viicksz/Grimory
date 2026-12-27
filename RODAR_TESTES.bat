@echo off
setlocal
cd /d "%~dp0"
title Grimory - Testes

if exist ".venv\Scripts\python.exe" (
    set "PYTHON=.venv\Scripts\python.exe"
) else (
    set "PYTHON=py -3"
)

%PYTHON% -c "import pytest, discord, dotenv" >nul 2>&1
if errorlevel 1 (
    echo Primeira vez: instalando a ferramenta de testes...
    %PYTHON% -m pip install -r requirements-dev.txt
    if errorlevel 1 (pause & exit /b 1)
)

echo Conferindo o projeto. Isso nao liga o bot nem mexe no Discord.
echo.
%PYTHON% -m pytest -q --disable-warnings
if errorlevel 1 (
    echo.
    echo [ATENCAO] Algum teste falhou. Copie o texto acima e peca ajuda.
) else (
    echo.
    echo [OK] Tudo certo.
)
pause
