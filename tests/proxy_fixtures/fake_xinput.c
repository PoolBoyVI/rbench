/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors */
/* Test fixture: stands in for the system xinput1_4.dll under the test build
   of the proxy, so that "a real controller is there" can be tested on a PC
   without one. The test sets the controller's state through fake_set and
   reads how often the proxy asked through fake_count.
   Only some of the real exports exist here: the proxy must cope with the
   others being absent. */
#include <windows.h>

typedef struct {
    WORD buttons;
    BYTE left_trigger;
    BYTE right_trigger;
    SHORT left_x;
    SHORT left_y;
    SHORT right_x;
    SHORT right_y;
} PAD;

typedef struct {
    DWORD packet;
    PAD pad;
} STATE;

typedef struct {
    BYTE type;
    BYTE sub_type;
    WORD flags;
    PAD pad;
    WORD left_motor;
    WORD right_motor;
} CAPS;

static volatile LONG s_connected;
static volatile LONG s_count[4];    /* get state, set state, get capabilities, ordinal 100 */
static STATE s_state;
static WORD s_last_motor[2];

void __cdecl fake_set(int connected, unsigned buttons, int left_x, int left_y, int right_x, int right_y)
{
    PAD pad;
    ZeroMemory(&pad, sizeof pad);
    pad.buttons = (WORD)buttons;
    pad.left_x = (SHORT)left_x;
    pad.left_y = (SHORT)left_y;
    pad.right_x = (SHORT)right_x;
    pad.right_y = (SHORT)right_y;
    if (memcmp(&pad, &s_state.pad, sizeof pad) != 0) {
        s_state.pad = pad;
        s_state.packet += 1;
    }
    s_connected = connected;
}

int __cdecl fake_count(int which)
{
    return which >= 0 && which < 4 ? s_count[which] : -1;
}

int __cdecl fake_last_motor(int which)
{
    return s_last_motor[which & 1];
}

static DWORD get_state(int which, DWORD user, STATE *state, WORD mask)
{
    InterlockedIncrement(&s_count[which]);
    if (user >= 4 || state == NULL)
        return ERROR_BAD_ARGUMENTS;
    if (user != 0 || !s_connected)
        return ERROR_DEVICE_NOT_CONNECTED;
    *state = s_state;
    state->pad.buttons &= mask;
    return ERROR_SUCCESS;
}

/* The real function hides the guide button (0x0400); ordinal 100 shows it. */
DWORD WINAPI XInputGetState(DWORD user, STATE *state)
{
    return get_state(0, user, state, 0xFBFF);
}

DWORD WINAPI fake_ordinal_100(DWORD user, STATE *state)
{
    return get_state(3, user, state, 0xFFFF);
}

DWORD WINAPI XInputSetState(DWORD user, WORD *motors)
{
    InterlockedIncrement(&s_count[1]);
    if (user >= 4 || motors == NULL)
        return ERROR_BAD_ARGUMENTS;
    if (user != 0 || !s_connected)
        return ERROR_DEVICE_NOT_CONNECTED;
    s_last_motor[0] = motors[0];
    s_last_motor[1] = motors[1];
    return ERROR_SUCCESS;
}

/* A device with a d-pad only: the proxy has to add what its keys can press. */
DWORD WINAPI XInputGetCapabilities(DWORD user, DWORD flags, CAPS *caps)
{
    InterlockedIncrement(&s_count[2]);
    if (user >= 4 || caps == NULL || flags > 1)
        return ERROR_BAD_ARGUMENTS;
    if (user != 0 || !s_connected)
        return ERROR_DEVICE_NOT_CONNECTED;
    ZeroMemory(caps, sizeof *caps);
    caps->type = 1;
    caps->sub_type = 2;
    caps->pad.buttons = 0x000F;
    return ERROR_SUCCESS;
}
