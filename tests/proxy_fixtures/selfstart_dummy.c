/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors */
/* Test fixture: stands in for a flight file that has no start function and
   starts by itself when it is loaded, which is what the proxy's load-only
   mode (RBENCH_HOOK_ENTRY=-) is for. It exports nothing. Its DllMain appends
   "loaded thread=<id>" to the file named by RBENCH_TEST_MARKER and starts a
   thread that appends "running thread=<id>". */
#include <windows.h>

static void mark(const char *name)
{
    WCHAR path[1024];
    char line[160];
    DWORD count = GetEnvironmentVariableW(L"RBENCH_TEST_MARKER", path, 1024);
    DWORD written;
    HANDLE file;

    if (count == 0 || count >= 1024)
        return;
    file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS,
                       FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE)
        return;
    wsprintfA(line, "%s thread=%lu\n", name, GetCurrentThreadId());
    WriteFile(file, line, (DWORD)lstrlenA(line), &written, NULL);
    CloseHandle(file);
}

static DWORD WINAPI own_thread(void *unused)
{
    UNREFERENCED_PARAMETER(unused);
    mark("running");
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID reserved)
{
    UNREFERENCED_PARAMETER(instance);
    UNREFERENCED_PARAMETER(reserved);
    if (reason == DLL_PROCESS_ATTACH) {
        /* Only a mark and a thread: the loader lock is held here. */
        HANDLE thread;
        mark("loaded");
        thread = CreateThread(NULL, 0, own_thread, NULL, 0, NULL);
        if (thread != NULL)
            CloseHandle(thread);
    }
    return TRUE;
}
