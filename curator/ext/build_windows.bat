@echo off
setlocal
cd /d "%~dp0"

set "OUT_MOD=%~dp0..\out\@mco_curator"
if not exist "build-win" mkdir "build-win"
if not exist "%OUT_MOD%\addons" mkdir "%OUT_MOD%\addons"

echo [1/3] Building mco_curator_x64.dll...
set "MINGW_INC="
set "MINGW_LIB="
for /f "delims=" %%G in ('where g++ 2^>nul') do (
    for %%D in ("%%~dpG..") do (
        if exist "%%~fD\include" set MINGW_INC=-I"%%~fD\include"
        if exist "%%~fD\lib" set MINGW_LIB=-L"%%~fD\lib"
    )
    goto :run_gpp
)
:run_gpp
g++ -std=c++17 -O2 -Wall -Wextra -pthread -shared %MINGW_INC% %MINGW_LIB% -o "build-win\mco_curator_x64.dll" "src\main.cpp" "src\http_winhttp.cpp" -lwinhttp -static -static-libgcc -static-libstdc++ -s
if errorlevel 1 goto :fail

echo [2/3] Packing mco_curator.pbo...
python "..\tools\pack_pbo.py" "..\addon\mco_curator" "%OUT_MOD%\addons\mco_curator.pbo"
if errorlevel 1 goto :fail

echo [3/3] Staging %OUT_MOD%...
copy /y "build-win\mco_curator_x64.dll" "%OUT_MOD%\mco_curator_x64.dll" >nul
if errorlevel 1 goto :fail

> "%OUT_MOD%\mod.cpp" (
    echo name = "[MCo] AI Curator";
    echo author = "MCo";
    echo tooltip = "MCo AI Curator & Remote Script Fetcher (Server-Only)";
)

echo Done! Staged: %OUT_MOD%
exit /b 0

:fail
echo Build failed!
exit /b 1
