/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors */
/* rbench XInput proxy: the log file.
   Every line is built in a buffer on the caller's stack and written with one
   WriteFile to a handle opened for appending, so lines from several threads
   never mix and no lock is needed (a lock could be left held by a thread that
   the exiting process has already ended). */
#include "proxy.h"
#include "proxy_version.h"

enum { LOG_UNTRIED, LOG_OPENING, LOG_OPEN, LOG_NONE };

static volatile LONG s_state = LOG_UNTRIED;
static HANDLE s_file = INVALID_HANDLE_VALUE;

static volatile LONG s_first_claimed[FN_COUNT];
static volatile LONG s_first_pending[FN_COUNT];
static LONGLONG s_first_qpc[FN_COUNT];
static DWORD s_first_thread[FN_COUNT];

LONGLONG rb_qpc(void)
{
    LARGE_INTEGER now;
    QueryPerformanceCounter(&now);
    return now.QuadPart;
}

static void put(RB_LINE *line, const char *bytes, size_t count)
{
    /* One byte stays free for the line end. */
    size_t room = RB_LINE_MAX - 1 - line->len;
    if (count > room)
        count = room;
    memcpy(line->text + line->len, bytes, count);
    line->len += count;
}

void rb_line_str(RB_LINE *line, const char *text)
{
    put(line, text, strlen(text));
}

void rb_line_u64(RB_LINE *line, ULONGLONG value)
{
    char digits[20];
    int at = 20;
    do {
        digits[--at] = (char)('0' + value % 10);
        value /= 10;
    } while (value != 0);
    put(line, digits + at, (size_t)(20 - at));
}

void rb_line_i64(RB_LINE *line, LONGLONG value)
{
    if (value < 0) {
        put(line, "-", 1);
        rb_line_u64(line, 0 - (ULONGLONG)value);
    } else {
        rb_line_u64(line, (ULONGLONG)value);
    }
}

void rb_line_hex(RB_LINE *line, ULONGLONG value)
{
    char digits[16];
    int at = 16;
    do {
        digits[--at] = "0123456789ABCDEF"[value & 15];
        value >>= 4;
    } while (value != 0);
    put(line, "0x", 2);
    put(line, digits + at, (size_t)(16 - at));
}

void rb_line_seconds(RB_LINE *line, LONGLONG micro)
{
    char milli[3];
    LONGLONG rest = (micro % 1000000) / 1000;
    rb_line_i64(line, micro / 1000000);
    milli[0] = (char)('0' + rest / 100);
    milli[1] = (char)('0' + rest / 10 % 10);
    milli[2] = (char)('0' + rest % 10);
    put(line, ".", 1);
    put(line, milli, 3);
}

void rb_line_wstr(RB_LINE *line, const WCHAR *text)
{
    while (*text != 0) {
        char utf8[4];
        int units = 1;
        int count;
        if (*text < 0x80) {
            utf8[0] = (char)*text;
            count = 1;
        } else {
            if (*text >= 0xD800 && *text <= 0xDBFF && text[1] >= 0xDC00 && text[1] <= 0xDFFF)
                units = 2;
            count = WideCharToMultiByte(CP_UTF8, 0, text, units, utf8, sizeof utf8, NULL, NULL);
            if (count <= 0) {
                utf8[0] = '?';
                count = 1;
            }
        }
        if (line->len + (size_t)count > RB_LINE_MAX - 1)
            return;
        put(line, utf8, (size_t)count);
        text += units;
    }
}

void rb_line_begin_at(RB_LINE *line, LONGLONG qpc)
{
    line->len = 0;
    rb_line_i64(line, qpc);
    put(line, " ", 1);
}

void rb_line_begin(RB_LINE *line)
{
    rb_line_begin_at(line, rb_qpc());
}

static void emit(HANDLE file, RB_LINE *line)
{
    DWORD written;
    line->text[line->len++] = '\n';
    WriteFile(file, line->text, (DWORD)line->len, &written, NULL);
}

void rb_line_end(RB_LINE *line)
{
    if (s_state == LOG_OPEN)
        emit(s_file, line);
}

void rb_log(const char *text)
{
    RB_LINE line;
    rb_line_begin(&line);
    rb_line_str(&line, text);
    rb_line_end(&line);
}

static void write_first_call(int fn)
{
    RB_LINE line;
    if (InterlockedCompareExchange(&s_first_pending[fn], 0, 1) != 1)
        return;
    rb_line_begin_at(&line, s_first_qpc[fn]);
    rb_line_str(&line, "xinput: first call of ");
    rb_line_str(&line, rb_function[fn].label);
    rb_line_str(&line, " on thread ");
    rb_line_u64(&line, s_first_thread[fn]);
    rb_line_end(&line);
}

void rb_log_pending(void)
{
    int fn;
    for (fn = 0; fn < FN_COUNT; fn++) {
        if (s_first_pending[fn])
            write_first_call(fn);
    }
}

/* Runs on the thread that calls the XInput function, once per function. It
   never opens the file: a call that comes before the log is open is written
   by the worker (or at detach) with the stamp taken here. The interlocked
   store before the read of s_state, and the same order in rb_log_open, make
   sure one side sees the other. */
void rb_log_first_call(int fn)
{
    if (InterlockedCompareExchange(&s_first_claimed[fn], 1, 0) != 0)
        return;
    s_first_qpc[fn] = rb_qpc();
    s_first_thread[fn] = GetCurrentThreadId();
    InterlockedExchange(&s_first_pending[fn], 1);
    if (s_state == LOG_OPEN)
        write_first_call(fn);
}

void rb_log_open(int at_detach)
{
    static WCHAR path[RB_PATH_MAX];
    static WCHAR module[RB_PATH_MAX];
    LARGE_INTEGER hz;
    RB_LINE line;
    HANDLE file;
    DWORD count;

    if (InterlockedCompareExchange(&s_state, LOG_OPENING, LOG_UNTRIED) != LOG_UNTRIED)
        return;
    count = GetEnvironmentVariableW(L"RBENCH_PROXY_LOG", path, RB_PATH_MAX);
    if (count == 0 || count >= RB_PATH_MAX) {
        InterlockedExchange(&s_state, LOG_NONE);
        return;
    }
    file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                       NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        InterlockedExchange(&s_state, LOG_NONE);
        return;
    }

    QueryPerformanceFrequency(&hz);
    rb_line_begin(&line);
    rb_line_str(&line, "proxy active: pid=");
    rb_line_u64(&line, GetCurrentProcessId());
    rb_line_str(&line, " exe=");
    module[0] = 0;
    GetModuleFileNameW(NULL, module, RB_PATH_MAX);
    module[RB_PATH_MAX - 1] = 0;
    rb_line_wstr(&line, module);
    rb_line_str(&line, " dll=");
    module[0] = 0;
    GetModuleFileNameW(rb_self, module, RB_PATH_MAX);
    module[RB_PATH_MAX - 1] = 0;
    rb_line_wstr(&line, module);
    /* The release, not a date: the build is reproducible (build.cmd, /Brepro). */
    rb_line_str(&line, " build=\"" RB_VERSION_TEXT "\"");
#ifdef RBENCH_PROXY_TEST
    rb_line_str(&line, " TEST-BUILD");
#endif
    rb_line_str(&line, " qpc_hz=");
    rb_line_i64(&line, hz.QuadPart);
    rb_line_str(&line, " virtual_controller=");
    rb_line_u64(&line, (ULONGLONG)rb_virtual);
    if (at_detach)
        rb_line_str(&line, " (written at detach: the worker thread had not run)");
    emit(file, &line);

    s_file = file;
    InterlockedExchange(&s_state, LOG_OPEN);
    rb_log_pending();
}

/* Called under the loader lock. At process exit the other threads are
   already gone, possibly in the middle of opening the log; then nothing is
   written. */
void rb_log_detach(int process_exit)
{
    RB_LINE line;
    if (s_state == LOG_UNTRIED)
        rb_log_open(1);
    if (s_state != LOG_OPEN)
        return;
    rb_log_pending();
    rb_line_begin(&line);
    rb_line_str(&line, process_exit ? "detach: process exit" : "detach: library unloaded");
    if (rb_virtual) {
        rb_line_str(&line, "; get-state calls for index 0: ");
        rb_line_u64(&line, rb_state_calls);
        rb_line_str(&line, "; key lines played: ");
        rb_line_u64(&line, rb_key_lines_played);
        rb_line_str(&line, ", skipped: ");
        rb_line_u64(&line, rb_key_lines_skipped);
    }
    rb_line_end(&line);
}
