:: check if we need to move back to the root of the project folder
for %%I in (.) do set CurrentDir=%%~nxI
if %CurrentDir%==scripts cd ..

set "MODE=--onefile"
set "DIST=dist/release"
set "NAME=Blender Launcher"
if "%~1"=="--onedir" (
    set "MODE=--onedir"
    set "DIST=dist/onedir"
    set "NAME=Blender Launcher Installer"
)

if exist __pycache__ rd /S /Q __pycache__
if exist build rd /S /Q build
if exist "%DIST%" rd /S /Q "%DIST%"
if exist "%NAME%.spec" del /Q "%NAME%.spec"

python -OO -m PyInstaller ^
--hidden-import "pynput.keyboard._win32" ^
--hidden-import "pynput.mouse._win32" ^
--clean ^
--noconsole ^
--noupx ^
%MODE% ^
--windowed ^
--icon="source\resources\icons\bl\bl.ico" ^
--name="%NAME%" ^
--version-file="version.txt" ^
--add-binary="source\resources\icons\winblender.ico;files" ^
--add-binary="source\resources\icons\bl\bl_file.ico;files" ^
--add-data="source\resources\api\blender_launcher_api.json;files" ^
--add-data="source\resources\api\stable_builds_api_windows.json;files" ^
--add-data="source\resources\localization\*.yml:localization" ^
--distpath="./%DIST%" ^
source\main.py
