/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors */
/* Test fixture: calls a get-state function in a tight native loop, so that
   the cost of one call can be measured without the cost of calling from
   Python. It has no shvi_core_start export, which also makes it the test's
   "hook without the entry point". */
#include <windows.h>

typedef DWORD (WINAPI *GET_STATE)(DWORD, void *);

/* Makes up to 'calls' calls, stopping early once 'limit_ticks' of the
   performance counter have passed (0: no limit). Returns the ticks spent and
   stores the number of calls made. */
__declspec(dllexport) LONGLONG __cdecl bench_get_state(GET_STATE function, DWORD user, LONGLONG calls,
                                                       LONGLONG limit_ticks, LONGLONG *made)
{
    BYTE state[32];
    LARGE_INTEGER begin, now;
    LONGLONG done = 0;

    QueryPerformanceCounter(&begin);
    now = begin;
    while (done < calls) {
        LONGLONG batch = calls - done < 1024 ? calls - done : 1024;
        LONGLONG i;
        for (i = 0; i < batch; i++)
            function(user, state);
        done += batch;
        QueryPerformanceCounter(&now);
        if (limit_ticks != 0 && now.QuadPart - begin.QuadPart >= limit_ticks)
            break;
    }
    *made = done;
    return now.QuadPart - begin.QuadPart;
}
