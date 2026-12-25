@echo off
chcp 65001 >nul
title IG to YouTube Playlist - Puxar Musicas Novas
cls

echo ======================================================================
echo       INSTAGRAM -^> YOUTUBE PLAYLIST (PUXAR MUSICAS NOVAS)
echo ======================================================================
echo.

cd /d "C:\Users\Mbello\Desktop\ig-to-youtube-playlist\.claude\worktrees\instagram-youtube-playlist"

set "PY_CMD="
if exist "C:\Users\Mbello\AppData\Local\Python\bin\python.exe" (
    set "PY_CMD=C:\Users\Mbello\AppData\Local\Python\bin\python.exe"
) else (
    where python >nul 2>&1 && set "PY_CMD=python"
)

if "%PY_CMD%"=="" (
    where py >nul 2>&1 && set "PY_CMD=py"
)

if "%PY_CMD%"=="" (
    echo [ERRO] Python nao encontrado no sistema!
    pause
    exit /b 1
)

echo [1/2] Puxando musicas novas do Instagram para o YouTube (sem duplicar via processed.json)...
echo.
"%PY_CMD%" -m igtoyt.main

echo.
echo [2/2] Aplicando separacao por estilos musicais na playlist do YouTube...
echo.
"%PY_CMD%" reorganize_playlist.py --apply

echo.
echo ======================================================================
echo Concluido.
pause
