/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors */
/* Test fixture: a console program that imports xinput1_4.dll through its
   import table, as the runners do, and polls controller 0 every 8 ms. With
   the proxy DLL beside it, Windows loads the proxy at process start; that is
   the path the Python-loaded tests cannot take.

   usage: host_sim.exe [any arguments]     (RBENCH_TEST_HOST_MS: how long to poll, default 1500)

   Output, one line each:
     module <path of the xinput1_4.dll in this process>
     thread <id of the polling thread>
     state <ms> <result> <packet> <buttons hex> <right x> <right y>     on every change
     vibration <result of XInputSetState(0)>
     polls <number of polls> */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct {
    DWORD packet;
    WORD buttons;
    BYTE left_trigger;
    BYTE right_trigger;
    SHORT left_x;
    SHORT left_y;
    SHORT right_x;
    SHORT right_y;
} STATE;

__declspec(dllimport) DWORD WINAPI XInputGetState(DWORD user, STATE *state);
__declspec(dllimport) DWORD WINAPI XInputSetState(DWORD user, WORD *motors);

int main(void)
{
    WCHAR path[1024];
    char text[32];
    STATE state, last;
    WORD motors[2] = { 0, 0 };
    DWORD last_result = 0xFFFFFFFF;
    DWORD duration = 1500;
    DWORD polls = 0;
    ULONGLONG begin;

    if (GetEnvironmentVariableA("RBENCH_TEST_HOST_MS", text, sizeof text) != 0)
        duration = (DWORD)atoi(text);
    path[0] = 0;
    GetModuleFileNameW(GetModuleHandleW(L"xinput1_4.dll"), path, 1024);
    printf("module %ls\n", path);
    printf("thread %lu\n", GetCurrentThreadId());
    ZeroMemory(&last, sizeof last);
    begin = GetTickCount64();
    while (GetTickCount64() - begin < duration) {
        DWORD result;
        ZeroMemory(&state, sizeof state);
        result = XInputGetState(0, &state);
        polls++;
        if (result != last_result || memcmp(&state, &last, sizeof state) != 0) {
            printf("state %llu %lu %lu %04X %d %d\n", GetTickCount64() - begin, result, state.packet,
                   state.buttons, state.right_x, state.right_y);
            last_result = result;
            last = state;
        }
        Sleep(8);
    }
    printf("vibration %lu\n", XInputSetState(0, motors));
    printf("polls %lu\n", polls);
    return 0;
}
