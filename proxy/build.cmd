@echo off
rem SPDX-License-Identifier: GPL-3.0-or-later
rem Copyright (C) 2026 The rbench contributors
rem
rem Builds rbench's XInput proxy xinput1_4.dll (x64, C, static C runtime) with Visual Studio 2022 (found by
rem vswhere, vcenv.cmd). Works from any current directory.
rem
rem   build.cmd                      the DLL a source checkout uses: proxy\build\xinput1_4.dll
rem   build.cmd /out <folder>        the same DLL in <folder> (the release build; tests use a temporary folder)
rem   build.cmd /test /out <folder>  the test build: it can load a stand-in for the system DLL
rem                                  (RBENCH_TEST_REAL_DLL; tests\test_proxy.py builds and uses it)
rem   build.cmd /test <folder>       the same (the older form)
rem
rem Reproducible: /Brepro, no date or time in the DLL, no build path in it (/PDBALTPATH); the version resource and
rem the version in the proxy's log header come from rbench\__init__.py. Two builds of one commit with one
rem compiler give the same bytes, wherever they are built.
rem Exit code 0 on success, 1 on any failure.
setlocal EnableExtensions

set "SRC=%~dp0"
set "OUT=%SRC%build"
set "DEFINES="
rem No parenthesised blocks here: with an argument expansion inside one, cmd.exe loses the exit code.
:arguments
if "%~1"=="" goto ready
if /i "%~1"=="/test" goto test_switch
if /i "%~1"=="/out" goto out_switch
goto usage
:test_switch
set "DEFINES=/DRBENCH_PROXY_TEST"
shift
if "%~1"=="" goto ready
if /i "%~1"=="/out" goto arguments
set "OUT=%~f1"
shift
goto arguments
:out_switch
if "%~2"=="" goto usage
set "OUT=%~f2"
shift
shift
goto arguments
:ready

rem The version: the line __version__ = "x.y.z" of rbench\__init__.py.
set "RB_VERSION="
for /f "usebackq tokens=2 delims==" %%V in (`findstr /r /b /c:"__version__ *=" "%SRC%..\rbench\__init__.py"`) do set "RB_VERSION=%%~V"
if not defined RB_VERSION goto no_version
set "RB_VERSION=%RB_VERSION: =%"
set "RB_VERSION=%RB_VERSION:"=%"
set "RB_VERSION_COMMA=%RB_VERSION:.=,%,0"

call "%SRC%vcenv.cmd"
if errorlevel 1 exit /b 1

if not exist "%OUT%\obj" mkdir "%OUT%\obj"
if not exist "%OUT%\obj" goto failed
rem A fresh build: cl /Zi adds to an existing vc.pdb, so files of an earlier build would change the result.
for %%F in (vc.pdb proxy.obj worker.obj log.obj version.res xinput1_4.lib xinput1_4.exp proxy_version.h) do (
    if exist "%OUT%\obj\%%F" del /q "%OUT%\obj\%%F"
)
for %%F in (xinput1_4.dll xinput1_4.pdb) do if exist "%OUT%\%%F" del /q "%OUT%\%%F"

> "%OUT%\obj\proxy_version.h" echo /* SPDX-License-Identifier: GPL-3.0-or-later */
>> "%OUT%\obj\proxy_version.h" echo /* Written by proxy\build.cmd from rbench\__init__.py. */
>> "%OUT%\obj\proxy_version.h" echo #define RB_VERSION_TEXT "%RB_VERSION%"
>> "%OUT%\obj\proxy_version.h" echo #define RB_VERSION_COMMA %RB_VERSION_COMMA%

rc /nologo /i "%OUT%\obj" /fo "%OUT%\obj\version.res" "%SRC%version.rc"
if errorlevel 1 goto failed

rem /MT: static C runtime, so the DLL needs nothing but KERNEL32.dll.
rem /Brepro: no time stamps; /PDBALTPATH: no build path inside the DLL.
cl /nologo /c /W4 /WX /O2 /MT /GS /Zi /Brepro /DUNICODE /D_UNICODE %DEFINES% /I "%OUT%\obj" ^
    /Fo"%OUT%\obj\\" /Fd"%OUT%\obj\vc.pdb" ^
    "%SRC%proxy.c" "%SRC%worker.c" "%SRC%log.c"
if errorlevel 1 goto failed

link /nologo /DLL /MACHINE:X64 /SUBSYSTEM:WINDOWS /WX /Brepro ^
    /DEF:"%SRC%xinput1_4.def" /OUT:"%OUT%\xinput1_4.dll" /IMPLIB:"%OUT%\obj\xinput1_4.lib" ^
    /DEBUG /PDB:"%OUT%\xinput1_4.pdb" /PDBALTPATH:xinput1_4.pdb ^
    /OPT:REF /OPT:ICF /INCREMENTAL:NO ^
    "%OUT%\obj\proxy.obj" "%OUT%\obj\worker.obj" "%OUT%\obj\log.obj" "%OUT%\obj\version.res" ^
    kernel32.lib
if errorlevel 1 goto failed

echo build.cmd: built "%OUT%\xinput1_4.dll" (rbench %RB_VERSION%)
exit /b 0

:usage
echo usage: build.cmd [/test] [/out ^<folder^>] 1>&2
exit /b 1

:no_version
echo build.cmd: no __version__ line in "%SRC%..\rbench\__init__.py" 1>&2
exit /b 1

:failed
echo build.cmd: FAILED 1>&2
exit /b 1
