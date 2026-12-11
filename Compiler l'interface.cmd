@echo off
setlocal
set "TRADUCTEUR=%~dp0"
set "CARGO=cargo.exe"
if exist "%USERPROFILE%\.cargo\bin\cargo.exe" set "CARGO=%USERPROFILE%\.cargo\bin\cargo.exe"
"%CARGO%" build --release --locked --manifest-path "%TRADUCTEUR%interface\Cargo.toml"
if errorlevel 1 exit /b 1
copy /Y "%TRADUCTEUR%interface\target\release\traducteur-3dx.exe" "%TRADUCTEUR%Traducteur 3DXChat.exe" >nul
exit /b %errorlevel%
