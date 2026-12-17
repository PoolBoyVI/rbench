@echo off
rem SPDX-License-Identifier: GPL-3.0-or-later
rem Copyright (C) 2026 The rbench contributors
rem
rem Builds the three launchers from launcher.c (design 8.1):
rem   rbench.exe          windowed, asInvoker            the app
rem   rbench-cli.exe      console, asInvoker             the command line
rem   rbench-capture.exe  windowed, requireAdministrator the capture broker
rem
rem   launcher\build.cmd <python home> [<out folder>]
rem
rem <python home>  a CPython installation for x64 with include\Python.h and libs\python3XY.lib: the same minor
rem                version as the embeddable runtime that goes into <install>\runtime (the launchers load
rem                runtime\python3XY.dll of that version).
rem <out folder>   where the programs go; default launcher\build.
rem
rem Needs Visual Studio (the Build Tools or any edition) with the C++ x64 tools: found with vswhere, 2022 (17.x)
rem first, else the newest installed version, as proxy\vcenv.cmd; unless cl.exe for x64 is on the PATH.
rem The version resource is rbench\__init__.py's __version__. No PDB, reproducible (/Brepro).
rem Exit code 0 when the three programs were built.

setlocal EnableExtensions DisableDelayedExpansion
set "RB_HERE=%~dp0"
set "RB_ROOT=%~dp0.."
set "RB_PYHOME=%~1"
set "RB_OUT=%~2"
if not defined RB_PYHOME goto usage
if not defined RB_OUT set "RB_OUT=%RB_HERE%build"
for %%I in ("%RB_PYHOME%") do set "RB_PYHOME=%%~fI"
for %%I in ("%RB_OUT%") do set "RB_OUT=%%~fI"
for %%I in ("%RB_ROOT%") do set "RB_ROOT=%%~fI"
set "RB_PY=%RB_PYHOME%\python.exe"
if not exist "%RB_PY%" goto no_python
if not exist "%RB_PYHOME%\include\Python.h" goto no_headers
if not exist "%RB_OUT%" mkdir "%RB_OUT%"
if not exist "%RB_OUT%" goto no_out

rem The Python of the headers names its library (python3XY) and the version header comes from rbench\__init__.py.
"%RB_PY%" -I -c "import sys; print('python%%d%%d' %% sys.version_info[:2])" > "%RB_OUT%\pytag.txt"
if errorlevel 1 goto no_python
set /p RB_PYLIB=<"%RB_OUT%\pytag.txt"
del "%RB_OUT%\pytag.txt"
if not exist "%RB_PYHOME%\libs\%RB_PYLIB%.lib" goto no_headers
"%RB_PY%" -I -c "import re, sys; text = open(sys.argv[1], encoding='utf-8').read(); v = re.search(r'__version__\s*=\s*[\x22\x27]([^\x22\x27]+)', text).group(1); n = (re.findall(r'\d+', v) + ['0'] * 4)[:4]; open(sys.argv[2], 'w', encoding='ascii').write('// SPDX-License-Identifier: GPL-3.0-or-later\n// Written by launcher/build.cmd from rbench/__init__.py.\n#define RB_VERSION_TEXT \x22%%s\x22\n#define RB_VERSION_COMMA %%s\n' %% (v, ','.join(n)))" "%RB_ROOT%\rbench\__init__.py" "%RB_OUT%\rbench_version.h"
if errorlevel 1 goto no_version

call :vcenv
if errorlevel 1 exit /b 1

call :one rbench RB_GUI WINDOWS
if errorlevel 1 exit /b 1
call :one rbench-cli RB_CLI CONSOLE
if errorlevel 1 exit /b 1
call :one rbench-capture RB_CAPTURE WINDOWS
if errorlevel 1 exit /b 1
del "%RB_OUT%\*.obj" "%RB_OUT%\*.res" 2>nul
echo built rbench.exe, rbench-cli.exe, rbench-capture.exe for %RB_PYLIB%.dll in %RB_OUT%
exit /b 0

rem ------------------------------------------------------------ one program: name, variant, subsystem
:one
pushd "%RB_HERE%"
rc /nologo /d %2 /i "%RB_OUT%" /fo "%RB_OUT%\%1.res" launcher.rc
set "RB_ERROR=%errorlevel%"
popd
if not "%RB_ERROR%"=="0" goto failed_rc
cl /nologo /c /O2 /W4 /WX /MT /GS /guard:cf /Brepro /DUNICODE /D_UNICODE /D%2 /I "%RB_PYHOME%\include" /Fo"%RB_OUT%\%1.obj" "%RB_HERE%launcher.c"
if errorlevel 1 goto failed_cl
link /nologo /OUT:"%RB_OUT%\%1.exe" "%RB_OUT%\%1.obj" "%RB_OUT%\%1.res" /LIBPATH:"%RB_PYHOME%\libs" %RB_PYLIB%.lib user32.lib shell32.lib delayimp.lib /DELAYLOAD:%RB_PYLIB%.dll /SUBSYSTEM:%3 /GUARD:CF /DYNAMICBASE /NXCOMPAT /HIGHENTROPYVA /MANIFEST:NO /INCREMENTAL:NO /OPT:REF /OPT:ICF /DEBUG:NONE /Brepro
if errorlevel 1 goto failed_link
exit /b 0

rem ------------------------------------------------------------ the compiler
rem No parenthesised blocks below: "Program Files (x86)" would end them early.
:vcenv
where cl.exe >nul 2>nul
if not errorlevel 1 if /i "%VSCMD_ARG_TGT_ARCH%"=="x64" exit /b 0
set "RB_PF86=%ProgramFiles(x86)%"
if not defined RB_PF86 set "RB_PF86=%ProgramFiles%"
set "RB_VSWHERE=%RB_PF86%\Microsoft Visual Studio\Installer\vswhere.exe"
set "RB_VCVARS="
if not exist "%RB_VSWHERE%" goto no_compiler
rem Visual Studio 2022 (version 17.x) first, as proxy\vcenv.cmd; then any newer version (GitHub's windows-2025 image).
for /f "usebackq delims=" %%I in (`call "%RB_VSWHERE%" -latest -products * -version "[17.0,18.0)" -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "RB_VCVARS=%%I\VC\Auxiliary\Build\vcvars64.bat"
if not defined RB_VCVARS for /f "usebackq delims=" %%I in (`call "%RB_VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "RB_VCVARS=%%I\VC\Auxiliary\Build\vcvars64.bat"
if not defined RB_VCVARS goto no_compiler
if not exist "%RB_VCVARS%" goto no_compiler
rem vcvars64.bat looks for vswhere.exe on the PATH and complains when it is not there.
set "PATH=%PATH%;%RB_PF86%\Microsoft Visual Studio\Installer"
call "%RB_VCVARS%" >nul
where cl.exe >nul 2>nul
if errorlevel 1 goto no_compiler
exit /b 0

rem ------------------------------------------------------------ messages
:usage
echo usage: launcher\build.cmd ^<python home^> [^<out folder^>] 1>&2
exit /b 2
:no_python
echo build.cmd: no working python.exe in "%RB_PYHOME%" 1>&2
exit /b 1
:no_headers
echo build.cmd: "%RB_PYHOME%" has no include\Python.h or libs\%RB_PYLIB%.lib (a full CPython install has them) 1>&2
exit /b 1
:no_out
echo build.cmd: cannot make "%RB_OUT%" 1>&2
exit /b 1
:no_version
echo build.cmd: no __version__ in "%RB_ROOT%\rbench\__init__.py" 1>&2
exit /b 1
:no_compiler
echo build.cmd: no Visual Studio with the C++ x64 compiler found (the Visual Studio 2022 Build Tools or newer) 1>&2
exit /b 1
:failed_rc
echo build.cmd: rc failed for %1 1>&2
exit /b 1
:failed_cl
echo build.cmd: cl failed for %1 1>&2
exit /b 1
:failed_link
echo build.cmd: link failed for %1 1>&2
exit /b 1
