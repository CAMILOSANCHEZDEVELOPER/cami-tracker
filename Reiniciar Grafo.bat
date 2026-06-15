@echo off
echo Reiniciando el servidor del grafo...
call "%~dp0Detener Grafo.bat"
call "%~dp0Iniciar Grafo.bat"
