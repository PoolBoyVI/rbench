@echo off
rem Builds proxy\build\xinput1_4.dll (x64, C, static C runtime) with the
rem Visual Studio 2022 Build Tools. Works from any current directory.
rem
rem   build.cmd                 the DLL that is used:  proxy\build\xinput1_4.dll
rem   build.cmd /test <folder>  the test build:        <folder>\xinput1_4.dll
rem                             (it can load a stand-in for the system DLL;
rem                             tests\test_proxy.py builds and uses it)
rem
rem Exit code 0 on success, 1 on any failure.
setlocal EnableExtensions

set "SRC=%~dp0"
set "OUT=%SRC%build"
set "DEFINES="
rem No parenthesised blocks here: with an argument expansion inside one,
rem cmd.exe loses the exit code.
if /i not "%~1"=="/test" goto ready
if "%~2"=="" goto usage
set "OUT=%~f2"
set "DEFINES=/DRBENCH_PROXY_TEST"
:ready

call "%SRC%vcenv.cmd"
if errorlevel 1 exit /b 1

if not exist "%OUT%\obj" mkdir "%OUT%\obj"
if not exist "%OUT%\obj" goto failed

rc /nologo /fo "%OUT%\obj\version.res" "%SRC%version.rc"
if errorlevel 1 goto failed

rem /MT: static C runtime, so the DLL needs nothing but KERNEL32.dll.
rem /PDBALTPATH: no build path inside the DLL.
cl /nologo /c /W4 /WX /O2 /MT /GS /Zi /DUNICODE /D_UNICODE %DEFINES% ^
    /Fo"%OUT%\obj\\" /Fd"%OUT%\obj\vc.pdb" ^
    "%SRC%proxy.c" "%SRC%worker.c" "%SRC%log.c"
if errorlevel 1 goto failed

link /nologo /DLL /MACHINE:X64 /SUBSYSTEM:WINDOWS /WX ^
    /DEF:"%SRC%xinput1_4.def" /OUT:"%OUT%\xinput1_4.dll" /IMPLIB:"%OUT%\obj\xinput1_4.lib" ^
    /DEBUG /PDB:"%OUT%\xinput1_4.pdb" /PDBALTPATH:xinput1_4.pdb ^
    /OPT:REF /OPT:ICF /INCREMENTAL:NO ^
    "%OUT%\obj\proxy.obj" "%OUT%\obj\worker.obj" "%OUT%\obj\log.obj" "%OUT%\obj\version.res" ^
    kernel32.lib
if errorlevel 1 goto failed

echo build.cmd: built "%OUT%\xinput1_4.dll"
exit /b 0

:usage
echo build.cmd: /test needs an output folder 1>&2
exit /b 1

:failed
echo build.cmd: FAILED 1>&2
exit /b 1
