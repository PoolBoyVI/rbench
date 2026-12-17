/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors */
/* rbench XInput proxy: shared declarations. */
#ifndef RBENCH_PROXY_H
#define RBENCH_PROXY_H

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <intrin.h>

#define RB_PATH_MAX 1024
#define RB_LINE_MAX 1024

/* XInput's public structures. They are declared here because the SDK's
   xinput.h also declares the functions this DLL defines. */
typedef struct {
    WORD buttons;
    BYTE left_trigger;
    BYTE right_trigger;
    SHORT left_x;
    SHORT left_y;
    SHORT right_x;
    SHORT right_y;
} XPAD;

typedef struct {
    DWORD packet;
    XPAD pad;
} XSTATE;

typedef struct {
    WORD left_motor;
    WORD right_motor;
} XVIBRATION;

typedef struct {
    BYTE type;
    BYTE sub_type;
    WORD flags;
    XPAD pad;
    XVIBRATION vibration;
} XCAPS;

C_ASSERT(sizeof(XPAD) == 12);
C_ASSERT(sizeof(XSTATE) == 16);
C_ASSERT(sizeof(XCAPS) == 20);

#define XPAD_START 0x0010
#define XPAD_A     0x1000
#define XPAD_B     0x2000

/* The exported functions, in the order of the dispatch tables. */
enum {
    FN_GET_STATE,
    FN_SET_STATE,
    FN_GET_CAPABILITIES,
    FN_ENABLE,
    FN_GET_BATTERY,
    FN_GET_KEYSTROKE,
    FN_GET_AUDIO_IDS,
    FN_ORD100,
    FN_ORD101,
    FN_ORD102,
    FN_ORD103,
    FN_ORD104,
    FN_ORD108,
    FN_ORD109,
    FN_COUNT
};

typedef void (*ANYFN)(void);

typedef DWORD (WINAPI *FN_STATE)(DWORD, XSTATE *);
typedef DWORD (WINAPI *FN_VIBRATION)(DWORD, XVIBRATION *);
typedef DWORD (WINAPI *FN_CAPS)(DWORD, DWORD, XCAPS *);
typedef void (WINAPI *FN_ENABLE_T)(BOOL);
typedef DWORD (WINAPI *FN_BATTERY)(DWORD, BYTE, void *);
typedef DWORD (WINAPI *FN_KEYSTROKE)(DWORD, DWORD, void *);
typedef DWORD (WINAPI *FN_AUDIO)(DWORD, WCHAR *, UINT *, WCHAR *, UINT *);
/* The exports without a name have no published signature. On x64 every
   argument is one register or one stack slot and the caller owns the stack,
   so passing six slots on is right for any function of up to six arguments. */
typedef DWORD_PTR (WINAPI *FN_SLOTS)(DWORD_PTR, DWORD_PTR, DWORD_PTR, DWORD_PTR, DWORD_PTR, DWORD_PTR);

typedef struct {
    const char *import;   /* name, or ordinal as MAKEINTRESOURCEA */
    const char *label;    /* for the log */
} RB_FUNCTION;

extern const RB_FUNCTION rb_function[FN_COUNT];

/* The virtual controller's state, one 64-bit word written by the worker and
   read by the XInput calls: buttons in bits 0-15, RB_V_RX / RB_V_RY when a
   stick key holds that axis, the axis values in bits 32-47 and 48-63. */
#define RB_V_RX 0x10000ull
#define RB_V_RY 0x20000ull

extern HINSTANCE rb_self;
extern int rb_active;                 /* RBENCH_PROXY=1 and the command line has run and --execute */
extern int rb_virtual;                /* active, and RBENCH_KEYS_FILE is set */
extern volatile LONG64 rb_virtual_word;
extern volatile LONG rb_real_present; /* a real controller answers on index 0 */
extern ULONGLONG rb_state_calls;      /* get-state calls for index 0 while the virtual controller is on */

extern ANYFN rb_real[FN_COUNT];
extern HMODULE rb_real_module;
extern DWORD rb_real_error;
extern WCHAR rb_real_path[RB_PATH_MAX];
void rb_ensure_real(void);

/* worker.c */
DWORD WINAPI rb_worker(void *unused);
extern ULONG rb_key_lines_played;
extern ULONG rb_key_lines_skipped;

/* log.c */
typedef struct {
    size_t len;
    char text[RB_LINE_MAX];
} RB_LINE;

LONGLONG rb_qpc(void);
void rb_line_begin(RB_LINE *line);
void rb_line_begin_at(RB_LINE *line, LONGLONG qpc);
void rb_line_str(RB_LINE *line, const char *text);
void rb_line_wstr(RB_LINE *line, const WCHAR *text);
void rb_line_u64(RB_LINE *line, ULONGLONG value);
void rb_line_i64(RB_LINE *line, LONGLONG value);
void rb_line_hex(RB_LINE *line, ULONGLONG value);
void rb_line_seconds(RB_LINE *line, LONGLONG micro);
void rb_line_end(RB_LINE *line);
void rb_log(const char *text);

void rb_log_open(int at_detach);
void rb_log_first_call(int fn);
void rb_log_pending(void);
void rb_log_detach(int process_exit);

#endif
