@echo off
rem SPDX-License-Identifier: GPL-3.0-or-later
rem Copyright (C) 2026 The rbench contributors
rem
rem Puts the x64 compiler of Visual Studio (the Build Tools or any edition with the C++ x64 tools) on the PATH of
rem the calling script: Visual Studio 2022 when it is installed, else the newest installed version (GitHub's
rem windows-2025 image has only a newer one). The installation is found with vswhere, the Visual Studio
rem installer's own locator (always in "%ProgramFiles(x86)%\Microsoft Visual Studio\Installer"), never by a fixed
rem folder, so the same script works on a developer's PC and on the CI image.
rem Exit code 1 when no compiler is found.
rem No setlocal: the caller needs the environment this script sets.
rem No parenthesised blocks: "Program Files (x86)" would end them early.

where cl.exe >nul 2>nul
if not errorlevel 1 if /i "%VSCMD_ARG_TGT_ARCH%"=="x64" exit /b 0

set "RB_PF86=%ProgramFiles(x86)%"
if not defined RB_PF86 set "RB_PF86=%ProgramFiles%"
set "RB_VSWHERE=%RB_PF86%\Microsoft Visual Studio\Installer\vswhere.exe"
set "RB_VCVARS="
if not exist "%RB_VSWHERE%" goto missing
rem Visual Studio 2022 (version 17.x) first, the compiler of the development PC; then any newer version.
for /f "usebackq delims=" %%I in (`call "%RB_VSWHERE%" -latest -products * -version "[17.0,18.0)" -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "RB_VCVARS=%%I\VC\Auxiliary\Build\vcvars64.bat"
if not defined RB_VCVARS for /f "usebackq delims=" %%I in (`call "%RB_VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "RB_VCVARS=%%I\VC\Auxiliary\Build\vcvars64.bat"
if not defined RB_VCVARS goto missing
if not exist "%RB_VCVARS%" goto missing

rem vcvars64.bat looks for vswhere.exe on the PATH and complains when it is not there.
set "PATH=%PATH%;%RB_PF86%\Microsoft Visual Studio\Installer"
call "%RB_VCVARS%" >nul
if errorlevel 1 goto broken
where cl.exe >nul 2>nul
if errorlevel 1 goto broken
set "RB_PF86="
set "RB_VSWHERE="
set "RB_VCVARS="
exit /b 0

:missing
echo vcenv.cmd: no Visual Studio with the C++ x64 compiler found (the Visual Studio 2022 Build Tools or newer) 1>&2
exit /b 1

:broken
echo vcenv.cmd: "%RB_VCVARS%" did not give a working cl.exe 1>&2
exit /b 1
