@echo off
rem Installs Bac2Bac KiCad plugin in KiCad 10 with a junction (folder link): KiCad loads
rem this folder directly. A change is picked up when KiCad restarts, or with
rem Tools > External Plugins > Refresh Plugins.
rem To uninstall: delete the folder bac2bac_kicad in scripting\plugins
rem (this only deletes the link, not this folder).

setlocal
set "SOURCE=%~dp0"
set "SOURCE=%SOURCE:~0,-1%"
set "PLUGINS=%USERPROFILE%\Documents\KiCad\10.0\scripting\plugins"
set "TARGET=%PLUGINS%\bac2bac_kicad"
set "OLD=%PLUGINS%\servante_ibom"

if not exist "%PLUGINS%" (
    echo KiCad plugin folder not found: %PLUGINS%
    exit /b 1
)
rem Link made by version 1.0. Without /s, rmdir removes a link but never a folder with files in it.
if exist "%OLD%" rmdir "%OLD%"
if exist "%TARGET%" (
    echo Already installed: %TARGET%
    exit /b 0
)
mklink /J "%TARGET%" "%SOURCE%"
if errorlevel 1 exit /b 1
echo Installed. Restart KiCad, or refresh the plugins in the PCB editor.
