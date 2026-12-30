@echo off
chcp 65001 >nul
title Update IvyeaOps Windows x64
cd /d "%~dp0"
start "" "%~dp0IvyeaOpsServer.exe" --update-existing
