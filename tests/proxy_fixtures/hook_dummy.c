/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors */
/* Test fixture: stands in for the script hook that the proxy starts.
   Each entry point appends one line to the file named by RBENCH_TEST_MARKER:
   "<name> thread=<id>". */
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

__declspec(dllexport) int __cdecl shvi_core_start(void)
{
    mark("shvi_core_start");
    return 4711;
}

__declspec(dllexport) int __cdecl other_entry(void)
{
    mark("other_entry");
    return -3;
}

__declspec(dllexport) int __cdecl slow_entry(void)
{
    mark("slow_entry begins");
    Sleep(700);
    mark("slow_entry ends");
    return 7;
}

__declspec(dllexport) int __cdecl faulting_entry(void)
{
    volatile int *nowhere = NULL;
    mark("faulting_entry");
    return *nowhere;
}
