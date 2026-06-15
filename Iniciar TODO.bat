@echo off
title Iniciar TODO - Tokens + Grafo
echo ============================================
echo   Iniciando Monitor de Tokens y Grafo...
echo ============================================
call "%~dp0Iniciar Tokens.bat" nopause
call "%~dp0Iniciar Grafo.bat" nopause
ping -n 2 127.0.0.1 >nul
start "" http://localhost:8099/?key=6969
echo.
echo  Centro (tokens+grafo):  http://localhost:8099   (contrasena: 6969)
echo.
echo Puedes cerrar esta ventana.
timeout /t 4 >nul
