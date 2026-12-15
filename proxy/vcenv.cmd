@echo off
rem Puts the x64 compiler of the Visual Studio 2022 Build Tools on the PATH
rem of the calling script. Exit code 1 when no compiler is found.
rem No setlocal: the caller needs the environment this script sets.
rem No parenthesised blocks: "Program Files (x86)" would end them early.

where cl.exe >nul 2>nul
if not errorlevel 1 if /i "%VSCMD_ARG_TGT_ARCH%"=="x64" exit /b 0

set "RB_PF86=%ProgramFiles(x86)%"
if not defined RB_PF86 set "RB_PF86=%ProgramFiles%"
set "RB_VSWHERE=%RB_PF86%\Microsoft Visual Studio\Installer\vswhere.exe"
set "RB_VCVARS=%RB_PF86%\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if exist "%RB_VCVARS%" goto found

rem Not in the usual place: ask the Visual Studio installer.
set "RB_VCVARS="
if not exist "%RB_VSWHERE%" goto missing
for /f "usebackq delims=" %%I in (`call "%RB_VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "RB_VCVARS=%%I\VC\Auxiliary\Build\vcvars64.bat"
if not defined RB_VCVARS goto missing
if not exist "%RB_VCVARS%" goto missing

:found
rem vcvars64.bat looks for vswhere.exe on the PATH and complains when it is not there.
if exist "%RB_VSWHERE%" set "PATH=%PATH%;%RB_PF86%\Microsoft Visual Studio\Installer"
call "%RB_VCVARS%" >nul
if errorlevel 1 goto broken
where cl.exe >nul 2>nul
if errorlevel 1 goto broken
set "RB_PF86="
set "RB_VSWHERE="
set "RB_VCVARS="
exit /b 0

:missing
echo vcenv.cmd: no Visual Studio 2022 Build Tools with the C++ x64 compiler found 1>&2
exit /b 1

:broken
echo vcenv.cmd: "%RB_VCVARS%" did not give a working cl.exe 1>&2
exit /b 1
