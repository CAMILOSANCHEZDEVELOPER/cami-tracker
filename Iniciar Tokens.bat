@echo off
title Monitor de Tokens
echo Iniciando Monitor de Tokens en http://localhost:8099 ...
start "Monitor de Tokens" /min python "%~dp0token_tracker.py" 8099
ping -n 3 127.0.0.1 >nul
if not "%1"=="nopause" start "" http://localhost:8099/?key=6969
echo Listo.
