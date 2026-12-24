@echo off
rem SPDX-License-Identifier: GPL-3.0-or-later
rem Copyright (C) 2026 The rbench contributors
rem Builds the test fixtures of tests\test_proxy.py into the folder given as
rem the first argument: hook_dummy.dll, selfstart_dummy.dll, fake_xinput.dll,
rem bench_helper.dll, host_sim.exe.
rem Exit code 0 on success, 1 on any failure.
setlocal EnableExtensions

set "SRC=%~dp0"
if "%~1"=="" goto usage
set "OUT=%~f1"

call "%SRC%..\..\proxy\vcenv.cmd"
if errorlevel 1 exit /b 1

if not exist "%OUT%\obj" mkdir "%OUT%\obj"
if not exist "%OUT%\obj" goto failed

cl /nologo /W4 /WX /O2 /MT /LD /Fo"%OUT%\obj\\" /Fe"%OUT%\hook_dummy.dll" "%SRC%hook_dummy.c" ^
    /link /NOLOGO /IMPLIB:"%OUT%\obj\hook_dummy.lib" kernel32.lib user32.lib
if errorlevel 1 goto failed

cl /nologo /W4 /WX /O2 /MT /LD /Fo"%OUT%\obj\\" /Fe"%OUT%\selfstart_dummy.dll" "%SRC%selfstart_dummy.c" ^
    /link /NOLOGO /IMPLIB:"%OUT%\obj\selfstart_dummy.lib" kernel32.lib user32.lib
if errorlevel 1 goto failed

cl /nologo /W4 /WX /O2 /MT /LD /Fo"%OUT%\obj\\" /Fe"%OUT%\fake_xinput.dll" "%SRC%fake_xinput.c" ^
    /link /NOLOGO /DEF:"%SRC%fake_xinput.def" /IMPLIB:"%OUT%\obj\fake_xinput.lib" kernel32.lib
if errorlevel 1 goto failed

cl /nologo /W4 /WX /O2 /MT /LD /Fo"%OUT%\obj\\" /Fe"%OUT%\bench_helper.dll" "%SRC%bench_helper.c" ^
    /link /NOLOGO /IMPLIB:"%OUT%\obj\bench_helper.lib" kernel32.lib
if errorlevel 1 goto failed

rem xinput.lib is the Windows SDK's import library for xinput1_4.dll.
cl /nologo /W4 /WX /O2 /MT /Fo"%OUT%\obj\\" /Fe"%OUT%\host_sim.exe" "%SRC%host_sim.c" ^
    /link /NOLOGO /SUBSYSTEM:CONSOLE kernel32.lib xinput.lib
if errorlevel 1 goto failed

echo build.cmd: built the fixtures in "%OUT%"
exit /b 0

:usage
echo usage: build.cmd ^<output folder^> 1>&2
exit /b 1

:failed
echo build.cmd: FAILED 1>&2
exit /b 1
