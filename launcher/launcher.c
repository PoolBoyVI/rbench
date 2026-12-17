/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors
 *
 * The launchers of rbench (design 2.1, 8.1): one source, three programs.
 *
 *   rbench.exe          RB_GUI      windowed, asInvoker: the app (rbench.gui_main.main)
 *   rbench-cli.exe      RB_CLI      console, asInvoker: the command line (rbench.cli.main)
 *   rbench-capture.exe  RB_CAPTURE  windowed (no window), requireAdministrator: the capture broker (rbench.broker.main)
 *
 * Each runs the Python of the install folder inside its own process, so the process keeps the program's name
 * (Task Manager, firewall, the administrator prompt):
 *
 *   <install>\rbench.exe, rbench-cli.exe, rbench-capture.exe
 *   <install>\runtime\    python3XY.dll, python3XY.zip (the standard library), *.pyd, their DLLs
 *   <install>\app\        the rbench package, routes\, presets\
 *
 * python3XY.dll is delay-loaded: the launcher first checks that it is there and loads it by its full path
 * (dependencies from the runtime folder), so a damaged install gets a message instead of a crash. The current
 * folder is taken out of the DLL search. Python starts isolated (no PYTHON* variables, no user site folder, no
 * current folder on sys.path, no .pyc written: the install folder is read-only); sys.path is the runtime's
 * python3XY.zip, runtime\Lib (when there), runtime and app. Every argument goes to rbench as sys.argv[1:]
 * (sys.argv[0] is the program). RBENCH_LAUNCHER is set to the program's full path (rbench.paths.install_root).
 *
 * Exit codes of the launcher itself: 120 the program's path cannot be read, 121 the runtime is missing or
 * damaged, 122 Python could not start. Otherwise the exit code is rbench's.
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <windows.h>
#include <shellapi.h>
#pragma warning(push)
#pragma warning(disable : 4201) /* delayimp.h: nameless union */
#include <delayimp.h>
#pragma warning(pop)

#if !defined(RB_GUI) && !defined(RB_CLI) && !defined(RB_CAPTURE)
#define RB_GUI 1
#endif

#if defined(RB_CLI)
#define RB_COMMAND L"import sys\nfrom rbench.cli import main\nsys.exit(main(sys.argv[1:]))\n"
#elif defined(RB_CAPTURE)
#define RB_COMMAND L"import sys\nfrom rbench.broker import main\nsys.exit(main(sys.argv[1:]))\n"
#else
#define RB_COMMAND L"import sys\nfrom rbench.gui_main import main\nsys.exit(main(sys.argv[1:]))\n"
#endif

#define RB_EXIT_PATH 120
#define RB_EXIT_RUNTIME 121
#define RB_EXIT_PYTHON 122
#define RB_PATH 32768

static wchar_t g_exe[RB_PATH], g_dir[RB_PATH], g_runtime[RB_PATH], g_dll[RB_PATH], g_dll_name[64];
static HMODULE g_python;

/* Words for the user: the console of rbench-cli, a message box of rbench.exe; the broker stays silent (its caller
 * reads the exit code). */
static void say(const wchar_t *what, const wchar_t *detail)
{
    wchar_t text[2048];
    _snwprintf_s(text, 2048, _TRUNCATE, L"%s%s%s", what, detail && *detail ? L"\n\n" : L"", detail ? detail : L"");
#if defined(RB_CLI)
    fwprintf(stderr, L"rbench: %s\n", text);
#elif defined(RB_CAPTURE)
    (void)text;
#else
    MessageBoxW(NULL, text, L"rbench", MB_ICONERROR | MB_OK | MB_SETFOREGROUND);
#endif
}

static int exists(const wchar_t *path)
{
    return GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

/* The delay-load helper asks before it loads python3XY.dll: it gets the copy loaded from the runtime folder. */
static FARPROC WINAPI delay_hook(unsigned notice, PDelayLoadInfo info)
{
    if (notice == dliNotePreLoadLibrary && g_python && info && info->szDll) {
        wchar_t name[64];
        size_t done = 0;
        if (mbstowcs_s(&done, name, 64, info->szDll, _TRUNCATE) == 0 && _wcsicmp(name, g_dll_name) == 0)
            return (FARPROC)g_python;
    }
    return NULL;
}

const PfnDliHook __pfnDliNotifyHook2 = delay_hook;

static int load_runtime(void)
{
    wchar_t detail[RB_PATH + 256];
    DWORD n = GetModuleFileNameW(NULL, g_exe, RB_PATH);
    if (n == 0 || n >= RB_PATH) {
        say(L"rbench cannot read the path of its own program.", NULL);
        return RB_EXIT_PATH;
    }
    wcscpy_s(g_dir, RB_PATH, g_exe);
    wchar_t *slash = wcsrchr(g_dir, L'\\');
    if (!slash) {
        say(L"rbench cannot read the path of its own program.", g_exe);
        return RB_EXIT_PATH;
    }
    *slash = 0;
    _snwprintf_s(g_runtime, RB_PATH, _TRUNCATE, L"%s\\runtime", g_dir);
    _snwprintf_s(g_dll_name, 64, _TRUNCATE, L"python%d%d.dll", PY_MAJOR_VERSION, PY_MINOR_VERSION);
    _snwprintf_s(g_dll, RB_PATH, _TRUNCATE, L"%s\\%s", g_runtime, g_dll_name);

    SetDllDirectoryW(L"");                  /* the current folder is no place to look for DLLs */
    if (!exists(g_dll)) {
        _snwprintf_s(detail, RB_PATH + 256, _TRUNCATE, L"%s is missing. Install rbench again.", g_dll);
        say(L"rbench's Python runtime is missing.", detail);
        return RB_EXIT_RUNTIME;
    }
    g_python = LoadLibraryExW(g_dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!g_python) {
        _snwprintf_s(detail, RB_PATH + 256, _TRUNCATE, L"%s could not be loaded (error %lu). Install rbench again.",
                     g_dll, GetLastError());
        say(L"rbench's Python runtime is damaged.", detail);
        return RB_EXIT_RUNTIME;
    }
    SetEnvironmentVariableW(L"RBENCH_LAUNCHER", g_exe);
    return 0;
}

static PyStatus add_path(PyConfig *config, const wchar_t *format, const wchar_t *a, int a_number, int b_number,
                         int only_if_there)
{
    wchar_t path[RB_PATH];
    _snwprintf_s(path, RB_PATH, _TRUNCATE, format, a, a_number, b_number);
    if (only_if_there && !exists(path))
        return PyStatus_Ok();
    return PyWideStringList_Append(&config->module_search_paths, path);
}

static int run(void)
{
    int code = load_runtime();
    if (code)
        return code;

    PyStatus status;
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.write_bytecode = 0;              /* the install folder is read-only */
    config.parse_argv = 0;                  /* every argument goes to rbench, none to Python */
    config.module_search_paths_set = 1;
#if defined(RB_CLI)
    config.install_signal_handlers = 1;     /* Ctrl+C is KeyboardInterrupt, as with python.exe */
    config.configure_c_stdio = 1;
#endif
    status = PyConfig_SetString(&config, &config.home, g_runtime);
    if (!PyStatus_Exception(status))
        status = PyConfig_SetString(&config, &config.executable, g_exe);
    if (!PyStatus_Exception(status))
        status = add_path(&config, L"%s\\python%d%d.zip", g_runtime, PY_MAJOR_VERSION, PY_MINOR_VERSION, 1);
    if (!PyStatus_Exception(status))
        status = add_path(&config, L"%s\\Lib", g_runtime, 0, 0, 1);
    if (!PyStatus_Exception(status))
        status = add_path(&config, L"%s", g_runtime, 0, 0, 0);
    if (!PyStatus_Exception(status))
        status = add_path(&config, L"%s\\app", g_dir, 0, 0, 0);
    if (!PyStatus_Exception(status))
        status = PyConfig_SetString(&config, &config.run_command, RB_COMMAND);
    if (!PyStatus_Exception(status)) {
        int argc = 0;
        wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
        if (argv) {
            argv[0] = g_exe;                /* sys.argv[0]: the program's full path */
            status = PyConfig_SetArgv(&config, argc, argv);
            LocalFree(argv);
        } else {
            wchar_t *only[1] = {g_exe};
            status = PyConfig_SetArgv(&config, 1, only);
        }
    }
    if (!PyStatus_Exception(status))
        status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {
        if (PyStatus_IsExit(status))
            return status.exitcode;
        wchar_t detail[1024];
        _snwprintf_s(detail, 1024, _TRUNCATE, L"%S%s%S. Install rbench again.", status.func ? status.func : "",
                     status.func ? L": " : L"", status.err_msg ? status.err_msg : "unknown error");
        say(L"rbench's Python could not start.", detail);
        return RB_EXIT_PYTHON;
    }
    return Py_RunMain();
}

#if defined(RB_CLI)
int wmain(void)
{
    return run();
}
#else
int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR line, int show)
{
    (void)instance;
    (void)previous;
    (void)line;
    (void)show;
    return run();
}
#endif
