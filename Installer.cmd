@echo off
setlocal
set "TRADUCTEUR=%~dp0"
if exist "%TRADUCTEUR%.venv\Scripts\python.exe" goto dependances
if exist "%TRADUCTEUR%..\..\.venv\Scripts\python.exe" (
  "%TRADUCTEUR%..\..\.venv\Scripts\python.exe" -m venv "%TRADUCTEUR%.venv"
) else (
  py -3.13 -m venv "%TRADUCTEUR%.venv"
)
if errorlevel 1 goto echec

:dependances
"%TRADUCTEUR%.venv\Scripts\python.exe" -m pip install -r "%TRADUCTEUR%requirements.txt"
if errorlevel 1 goto echec
"%TRADUCTEUR%.venv\Scripts\python.exe" -X utf8 "%TRADUCTEUR%installer_modeles.py"
if errorlevel 1 goto echec
if not exist "%TRADUCTEUR%Traducteur 3DXChat.exe" (
  call "%TRADUCTEUR%Compiler l'interface.cmd"
  if errorlevel 1 goto echec
)
echo Installation terminee.
pause
exit /b

:echec
echo Installation interrompue.
pause
exit /b 1
