@echo off
setlocal
set "TRADUCTEUR=%~dp0"
if not exist "%TRADUCTEUR%.venv\Scripts\pythonw.exe" goto installation
if not exist "%TRADUCTEUR%modeles\en-fr\installation.json" goto installation
if not exist "%TRADUCTEUR%modeles\fr-en\installation.json" goto installation
if not exist "%TRADUCTEUR%Traducteur 3DXChat.exe" goto installation
start "" "%TRADUCTEUR%Traducteur 3DXChat.exe"
exit /b

:installation
echo Lance d'abord Installer.cmd dans le dossier du traducteur.
pause
exit /b 1
