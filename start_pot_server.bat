@echo off
REM Starts the bgutil-ytdlp-pot-provider PO Token server that yt-dlp needs
REM to pull real audio/video formats for age-restricted (+18) YouTube videos.
REM Keep this running in its own window whenever you use `python server.py`.
REM Installed outside the repo at C:\Users\Mbello\tools\bgutil-ytdlp-pot-provider
REM (see CLAUDE.md for the full setup/rebuild steps).
cd /d "C:\Users\Mbello\tools\bgutil-ytdlp-pot-provider\server"
node build\main.js
