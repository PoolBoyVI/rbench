/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors */
/* rbench XInput proxy: DllMain, the exports, the real DLL, the merge of the
   virtual controller into what the real DLL reports. */
#include "proxy.h"

#pragma intrinsic(_InterlockedCompareExchange128)

HINSTANCE rb_self;
int rb_active;
int rb_virtual;
volatile LONG64 rb_virtual_word;
volatile LONG rb_real_present;
ULONGLONG rb_state_calls;

ANYFN rb_real[FN_COUNT];
HMODULE rb_real_module;
DWORD rb_real_error;
WCHAR rb_real_path[RB_PATH_MAX];

const RB_FUNCTION rb_function[FN_COUNT] = {
    { "XInputGetState", "XInputGetState" },
    { "XInputSetState", "XInputSetState" },
    { "XInputGetCapabilities", "XInputGetCapabilities" },
    { "XInputEnable", "XInputEnable" },
    { "XInputGetBatteryInformation", "XInputGetBatteryInformation" },
    { "XInputGetKeystroke", "XInputGetKeystroke" },
    { "XInputGetAudioDeviceIds", "XInputGetAudioDeviceIds" },
    { MAKEINTRESOURCEA(100), "ordinal 100 (get state with the guide button)" },
    { MAKEINTRESOURCEA(101), "ordinal 101" },
    { MAKEINTRESOURCEA(102), "ordinal 102" },
    { MAKEINTRESOURCEA(103), "ordinal 103" },
    { MAKEINTRESOURCEA(104), "ordinal 104" },
    { MAKEINTRESOURCEA(108), "ordinal 108" },
    { MAKEINTRESOURCEA(109), "ordinal 109" },
};

/* ---- the real DLL ---- */

static INIT_ONCE s_real_once = INIT_ONCE_STATIC_INIT;

/* Stands in for any function the real DLL could not give. Extra arguments
   are harmless on x64. */
static DWORD_PTR WINAPI no_real_function(void)
{
    return ERROR_DEVICE_NOT_CONNECTED;
}

static BOOL CALLBACK load_real(PINIT_ONCE once, PVOID parameter, PVOID *context)
{
    static const WCHAR name[] = L"\\xinput1_4.dll";
    HMODULE module = NULL;
    DWORD flags = LOAD_LIBRARY_SEARCH_SYSTEM32;
    UINT length;
    int fn;

    UNREFERENCED_PARAMETER(once);
    UNREFERENCED_PARAMETER(parameter);
    UNREFERENCED_PARAMETER(context);

    /* Always a full path: by bare name the loader would hand this DLL back. */
    length = GetSystemDirectoryW(rb_real_path, RB_PATH_MAX);
    if (length == 0 || length + ARRAYSIZE(name) > RB_PATH_MAX) {
        rb_real_path[0] = 0;
        rb_real_error = ERROR_BUFFER_OVERFLOW;
    } else {
        memcpy(rb_real_path + length, name, sizeof name);
    }
#ifdef RBENCH_PROXY_TEST
    {
        /* The test build can be pointed at a stand-in for the real DLL. */
        static WCHAR stand_in[RB_PATH_MAX];
        DWORD count = GetEnvironmentVariableW(L"RBENCH_TEST_REAL_DLL", stand_in, RB_PATH_MAX);
        if (count != 0 && count < RB_PATH_MAX) {
            memcpy(rb_real_path, stand_in, ((size_t)count + 1) * sizeof(WCHAR));
            flags = LOAD_WITH_ALTERED_SEARCH_PATH;
        }
    }
#endif
    if (rb_real_path[0] != 0) {
        module = LoadLibraryExW(rb_real_path, NULL, flags);
        if (module == NULL) {
            rb_real_error = GetLastError();
        } else if (module == rb_self) {
            /* This file was put into the system folder: forwarding to it would never end. */
            module = NULL;
            rb_real_error = ERROR_CIRCULAR_DEPENDENCY;
        }
    }
    for (fn = 0; fn < FN_COUNT; fn++) {
        FARPROC found = module != NULL ? GetProcAddress(module, rb_function[fn].import) : NULL;
        rb_real[fn] = found != NULL ? (ANYFN)found : (ANYFN)no_real_function;
    }
    rb_real_module = module;
    return TRUE;
}

void rb_ensure_real(void)
{
    InitOnceExecuteOnce(&s_real_once, load_real, NULL, NULL);
}

/* ---- the virtual controller, merged ---- */

/* The state last returned and its packet number, kept in one 128-bit value
   so that it can be compared and replaced without a lock:
   low half = packet number | first four bytes of the pad << 32,
   high half = the other eight bytes of the pad. */
typedef struct {
    __declspec(align(16)) LONG64 half[2];
} RB_RETURNED;

static RB_RETURNED s_returned_state;
static RB_RETURNED s_returned_state_ex;

/* The packet number for a state about to be returned: the same as last time
   when the state is the same, one more when it differs. */
static DWORD packet_for(RB_RETURNED *returned, const XPAD *pad)
{
    ULONG first;
    LONG64 rest;
    LONG64 seen[2];

    memcpy(&first, pad, 4);
    memcpy(&rest, (const BYTE *)pad + 4, 8);
    seen[0] = returned->half[0];
    seen[1] = returned->half[1];
    for (;;) {
        DWORD packet = (DWORD)seen[0];
        LONG64 low;
        if ((ULONG)((ULONG64)seen[0] >> 32) == first && seen[1] == rest)
            return packet;
        packet += 1;
        low = (LONG64)((ULONG64)packet | ((ULONG64)first << 32));
        /* On failure 'seen' receives the current value and the loop decides again. */
        if (_InterlockedCompareExchange128(returned->half, rest, low, seen))
            return packet;
    }
}

static __forceinline void add_virtual(XPAD *pad)
{
    ULONG64 word = (ULONG64)rb_virtual_word;
    pad->buttons |= (WORD)word;
    if (word & RB_V_RX)
        pad->right_x = (SHORT)(word >> 32);
    if (word & RB_V_RY)
        pad->right_y = (SHORT)(word >> 48);
}

/* The real DLL is asked on the caller's thread only while a real controller
   is known to be there. Asking it about an empty slot is slow (tens of
   microseconds, on some systems milliseconds), and with the virtual
   controller on, index 0 is asked every 8 ms; so the empty slot is asked
   again by the worker, once a second. */
static __forceinline DWORD virtual_state(int fn, RB_RETURNED *returned, DWORD user, XSTATE *state)
{
    FN_STATE real = (FN_STATE)rb_real[fn];
    XPAD pad;

    if (user != 0)
        return real(user, state);
    if (state == NULL)
        return ERROR_BAD_ARGUMENTS;
    rb_state_calls++;
    memset(&pad, 0, sizeof pad);
    if (rb_real_present) {
        DWORD result = real(0, state);
        if (result == ERROR_SUCCESS)
            pad = state->pad;
        else if (result == ERROR_DEVICE_NOT_CONNECTED)
            rb_real_present = 0;
        else
            return result;
    }
    add_virtual(&pad);
    state->packet = packet_for(returned, &pad);
    state->pad = pad;
    return ERROR_SUCCESS;
}

static DWORD WINAPI virtual_get_state(DWORD user, XSTATE *state)
{
    return virtual_state(FN_GET_STATE, &s_returned_state, user, state);
}

static DWORD WINAPI virtual_get_state_ex(DWORD user, XSTATE *state)
{
    return virtual_state(FN_ORD100, &s_returned_state_ex, user, state);
}

static DWORD WINAPI virtual_get_capabilities(DWORD user, DWORD flags, XCAPS *caps)
{
    FN_CAPS real = (FN_CAPS)rb_real[FN_GET_CAPABILITIES];

    if (user != 0)
        return real(user, flags, caps);
    if (rb_real_present) {
        DWORD result = real(0, flags, caps);
        if (result == ERROR_SUCCESS) {
            caps->pad.buttons |= XPAD_A | XPAD_B | XPAD_START;
            if (caps->pad.right_x == 0)
                caps->pad.right_x = -64;
            if (caps->pad.right_y == 0)
                caps->pad.right_y = -64;
            return ERROR_SUCCESS;
        }
        if (result != ERROR_DEVICE_NOT_CONNECTED)
            return result;
        rb_real_present = 0;
    }
    /* The real DLL's own argument rules: flags 0 or 1 (gamepads only). */
    if (caps == NULL || flags > 1)
        return ERROR_BAD_ARGUMENTS;
    /* An ordinary gamepad, with the value masks a wired Xbox pad reports. */
    memset(caps, 0, sizeof *caps);
    caps->type = 1;
    caps->sub_type = 1;
    caps->pad.buttons = 0xF3FF;
    caps->pad.left_trigger = 0xFF;
    caps->pad.right_trigger = 0xFF;
    caps->pad.left_x = -64;
    caps->pad.left_y = -64;
    caps->pad.right_x = -64;
    caps->pad.right_y = -64;
    caps->vibration.left_motor = 0xFF;
    caps->vibration.right_motor = 0xFF;
    return ERROR_SUCCESS;
}

/* A program that sees a controller on index 0 sends it vibration. Without a
   real controller that call must not reach the real DLL: it is the slow
   empty-slot case, and it would come on whatever thread the title rumbles
   from. */
static DWORD WINAPI virtual_set_state(DWORD user, XVIBRATION *vibration)
{
    FN_VIBRATION real = (FN_VIBRATION)rb_real[FN_SET_STATE];

    if (user != 0)
        return real(user, vibration);
    if (rb_real_present) {
        DWORD result = real(0, vibration);
        if (result != ERROR_DEVICE_NOT_CONNECTED)
            return result;
        rb_real_present = 0;
    }
    return vibration == NULL ? ERROR_BAD_ARGUMENTS : ERROR_SUCCESS;
}

/* ---- dispatch ---- */

/* Each export jumps through its slot. A slot first holds a function that
   loads the real DLL and then puts the lasting target into the slot: the
   real function, or the merging one when the virtual controller is on. From
   then on a forwarded call costs one indirect jump. */
static ANYFN s_call[FN_COUNT];

static ANYFN first_call(int fn)
{
    ANYFN target;

    rb_ensure_real();
    if (rb_active)
        rb_log_first_call(fn);
    target = rb_real[fn];
    if (rb_virtual) {
        switch (fn) {
        case FN_GET_STATE:
            target = (ANYFN)virtual_get_state;
            break;
        case FN_ORD100:
            target = (ANYFN)virtual_get_state_ex;
            break;
        case FN_GET_CAPABILITIES:
            target = (ANYFN)virtual_get_capabilities;
            break;
        case FN_SET_STATE:
            target = (ANYFN)virtual_set_state;
            break;
        default:
            break;
        }
    }
    s_call[fn] = target;
    return target;
}

static DWORD WINAPI first_get_state(DWORD user, XSTATE *state)
{
    return ((FN_STATE)first_call(FN_GET_STATE))(user, state);
}

static DWORD WINAPI first_set_state(DWORD user, XVIBRATION *vibration)
{
    return ((FN_VIBRATION)first_call(FN_SET_STATE))(user, vibration);
}

static DWORD WINAPI first_get_capabilities(DWORD user, DWORD flags, XCAPS *caps)
{
    return ((FN_CAPS)first_call(FN_GET_CAPABILITIES))(user, flags, caps);
}

static void WINAPI first_enable(BOOL enable)
{
    ((FN_ENABLE_T)first_call(FN_ENABLE))(enable);
}

static DWORD WINAPI first_get_battery(DWORD user, BYTE kind, void *information)
{
    return ((FN_BATTERY)first_call(FN_GET_BATTERY))(user, kind, information);
}

static DWORD WINAPI first_get_keystroke(DWORD user, DWORD reserved, void *keystroke)
{
    return ((FN_KEYSTROKE)first_call(FN_GET_KEYSTROKE))(user, reserved, keystroke);
}

static DWORD WINAPI first_get_audio_ids(DWORD user, WCHAR *render, UINT *render_count, WCHAR *capture, UINT *capture_count)
{
    return ((FN_AUDIO)first_call(FN_GET_AUDIO_IDS))(user, render, render_count, capture, capture_count);
}

static DWORD WINAPI first_ordinal_100(DWORD user, XSTATE *state)
{
    return ((FN_STATE)first_call(FN_ORD100))(user, state);
}

#define FIRST_SLOTS(name, fn) \
    static DWORD_PTR WINAPI name(DWORD_PTR a, DWORD_PTR b, DWORD_PTR c, DWORD_PTR d, DWORD_PTR e, DWORD_PTR f) \
    { \
        return ((FN_SLOTS)first_call(fn))(a, b, c, d, e, f); \
    }

FIRST_SLOTS(first_ordinal_101, FN_ORD101)
FIRST_SLOTS(first_ordinal_102, FN_ORD102)
FIRST_SLOTS(first_ordinal_103, FN_ORD103)
FIRST_SLOTS(first_ordinal_104, FN_ORD104)
FIRST_SLOTS(first_ordinal_108, FN_ORD108)
FIRST_SLOTS(first_ordinal_109, FN_ORD109)

static ANYFN s_call[FN_COUNT] = {
    (ANYFN)first_get_state,
    (ANYFN)first_set_state,
    (ANYFN)first_get_capabilities,
    (ANYFN)first_enable,
    (ANYFN)first_get_battery,
    (ANYFN)first_get_keystroke,
    (ANYFN)first_get_audio_ids,
    (ANYFN)first_ordinal_100,
    (ANYFN)first_ordinal_101,
    (ANYFN)first_ordinal_102,
    (ANYFN)first_ordinal_103,
    (ANYFN)first_ordinal_104,
    (ANYFN)first_ordinal_108,
    (ANYFN)first_ordinal_109,
};

/* ---- the exports (names and ordinals in xinput1_4.def) ---- */

DWORD WINAPI XInputGetState(DWORD user, XSTATE *state)
{
    return ((FN_STATE)s_call[FN_GET_STATE])(user, state);
}

DWORD WINAPI XInputSetState(DWORD user, XVIBRATION *vibration)
{
    return ((FN_VIBRATION)s_call[FN_SET_STATE])(user, vibration);
}

DWORD WINAPI XInputGetCapabilities(DWORD user, DWORD flags, XCAPS *caps)
{
    return ((FN_CAPS)s_call[FN_GET_CAPABILITIES])(user, flags, caps);
}

void WINAPI XInputEnable(BOOL enable)
{
    ((FN_ENABLE_T)s_call[FN_ENABLE])(enable);
}

DWORD WINAPI XInputGetBatteryInformation(DWORD user, BYTE kind, void *information)
{
    return ((FN_BATTERY)s_call[FN_GET_BATTERY])(user, kind, information);
}

DWORD WINAPI XInputGetKeystroke(DWORD user, DWORD reserved, void *keystroke)
{
    return ((FN_KEYSTROKE)s_call[FN_GET_KEYSTROKE])(user, reserved, keystroke);
}

DWORD WINAPI XInputGetAudioDeviceIds(DWORD user, WCHAR *render, UINT *render_count, WCHAR *capture, UINT *capture_count)
{
    return ((FN_AUDIO)s_call[FN_GET_AUDIO_IDS])(user, render, render_count, capture, capture_count);
}

DWORD WINAPI rb_ordinal_100(DWORD user, XSTATE *state)
{
    return ((FN_STATE)s_call[FN_ORD100])(user, state);
}

#define EXPORT_SLOTS(name, fn) \
    DWORD_PTR WINAPI name(DWORD_PTR a, DWORD_PTR b, DWORD_PTR c, DWORD_PTR d, DWORD_PTR e, DWORD_PTR f) \
    { \
        return ((FN_SLOTS)s_call[fn])(a, b, c, d, e, f); \
    }

EXPORT_SLOTS(rb_ordinal_101, FN_ORD101)
EXPORT_SLOTS(rb_ordinal_102, FN_ORD102)
EXPORT_SLOTS(rb_ordinal_103, FN_ORD103)
EXPORT_SLOTS(rb_ordinal_104, FN_ORD104)
EXPORT_SLOTS(rb_ordinal_108, FN_ORD108)
EXPORT_SLOTS(rb_ordinal_109, FN_ORD109)

/* ---- activation ---- */

/* Whether the process command line has the arguments 'run' and '--execute'
   (after the program name), split by the rules of the C runtime. */
static int command_line_asks(const WCHAR *text)
{
    WCHAR word[16];
    int has_run = 0;
    int has_execute = 0;

    if (*text == L'"') {
        text++;
        while (*text != 0 && *text != L'"')
            text++;
        if (*text == L'"')
            text++;
    } else {
        while (*text != 0 && *text != L' ' && *text != L'\t')
            text++;
    }
    for (;;) {
        /* 'length' counts every character; only the first ones are kept,
           because a longer argument is neither of the two. */
        size_t length = 0;
        int quoted = 0;

        while (*text == L' ' || *text == L'\t')
            text++;
        if (*text == 0)
            break;
        for (;;) {
            size_t slashes = 0;
            int copy = 1;

            while (*text == L'\\') {
                text++;
                slashes++;
            }
            if (*text == L'"') {
                if (slashes % 2 == 0) {
                    if (quoted && text[1] == L'"') {
                        text++;
                    } else {
                        copy = 0;
                        quoted = !quoted;
                    }
                }
                slashes /= 2;
            }
            for (; slashes != 0; slashes--) {
                if (length < ARRAYSIZE(word) - 1)
                    word[length] = L'\\';
                length++;
            }
            if (*text == 0 || (!quoted && (*text == L' ' || *text == L'\t')))
                break;
            if (copy) {
                if (length < ARRAYSIZE(word) - 1)
                    word[length] = *text;
                length++;
            }
            text++;
        }
        if (length < ARRAYSIZE(word)) {
            word[length] = 0;
            if (wcscmp(word, L"run") == 0)
                has_run = 1;
            else if (wcscmp(word, L"--execute") == 0)
                has_execute = 1;
        }
    }
    return has_run && has_execute;
}

/* Under the loader lock: environment, command line, one thread. Files, the
   real DLL and the hook are left to the worker thread and to first use. */
static void activate_if_asked(void)
{
    WCHAR value[4];
    HMODULE pinned;
    HANDLE thread;

    if (GetEnvironmentVariableW(L"RBENCH_PROXY", value, ARRAYSIZE(value)) != 1 || value[0] != L'1')
        return;
    if (!command_line_asks(GetCommandLineW()))
        return;
    /* The worker runs this DLL's code for the life of the process. */
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN | GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
                            (const WCHAR *)(void *)&rb_self, &pinned))
        return;
    /* Decided before any XInput call can come, and never changed. A too
       small buffer still tells that the variable has a value. */
    rb_virtual = GetEnvironmentVariableW(L"RBENCH_KEYS_FILE", value, ARRAYSIZE(value)) != 0;
    rb_active = 1;
    thread = CreateThread(NULL, 0, rb_worker, NULL, 0, NULL);
    if (thread != NULL) {
        CloseHandle(thread);
    } else {
        rb_virtual = 0;
        rb_active = 0;
    }
}

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID reserved)
{
    static LONG attached;

    if (reason == DLL_PROCESS_ATTACH) {
        if (InterlockedExchange(&attached, 1) == 0) {
            rb_self = instance;
            activate_if_asked();
        }
    } else if (reason == DLL_PROCESS_DETACH) {
        if (rb_active)
            rb_log_detach(reserved != NULL);
    }
    return TRUE;
}
