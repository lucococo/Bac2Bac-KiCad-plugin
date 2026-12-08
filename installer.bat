@echo off
rem Installe Bac2Bac KiCad plugin dans KiCad 10 par une jonction (lien de dossier) :
rem KiCad charge directement ce dossier ; une modification est prise en compte au
rem redemarrage de KiCad, ou via Outils > Plugins externes > Actualiser les plugins.
rem Desinstaller : supprimer le dossier servante_ibom dans scripting\plugins
rem (cela ne supprime que le lien, pas ce dossier-ci).

setlocal
set "SOURCE=%~dp0"
set "SOURCE=%SOURCE:~0,-1%"
set "PLUGINS=%USERPROFILE%\Documents\KiCad\10.0\scripting\plugins"
set "CIBLE=%PLUGINS%\servante_ibom"

if not exist "%PLUGINS%" (
    echo Dossier des plugins KiCad introuvable : %PLUGINS%
    exit /b 1
)
if exist "%CIBLE%" (
    echo Deja installe : %CIBLE%
    exit /b 0
)
mklink /J "%CIBLE%" "%SOURCE%"
if errorlevel 1 exit /b 1
echo Installe. Redemarrez KiCad ou actualisez les plugins dans l'editeur de PCB.
