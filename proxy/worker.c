/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 The rbench contributors */
/* rbench XInput proxy: the worker thread. It opens the log, loads the real
   DLL, starts the hook, then follows the keys file and plays its lines on
   the virtual controller. */
#include "proxy.h"

ULONG rb_key_lines_played;
ULONG rb_key_lines_skipped;

static LONGLONG s_hz;

/* ---- the hook ---- */

static DWORD s_fault_code;
static void *s_fault_address;

static int hook_fault(EXCEPTION_POINTERS *fault)
{
    s_fault_code = fault->ExceptionRecord->ExceptionCode;
    s_fault_address = fault->ExceptionRecord->ExceptionAddress;
    /* After a stack overflow the thread has no guard page left to go on with. */
    return s_fault_code == EXCEPTION_STACK_OVERFLOW ? EXCEPTION_CONTINUE_SEARCH : EXCEPTION_EXECUTE_HANDLER;
}

/* The hook's two variables:
     RBENCH_HOOK_DLL    the file to load into the program; without it nothing is loaded
     RBENCH_HOOK_ENTRY  the export to call once the file is loaded (default shvi_core_start);
                        "-" means load only: nothing is called, for a file that starts by
                        itself when it is loaded
   A file without the named export stays loaded and uncalled. That is also what a proxy from
   before "load only" does with "-": it looks for an export of that name and finds none. */
static void start_hook(void)
{
    static WCHAR given[RB_PATH_MAX];
    static WCHAR path[RB_PATH_MAX];
    char entry[128];
    RB_LINE line;
    HMODULE module;
    FARPROC start;
    LONGLONG before;
    DWORD count;
    DWORD attributes;
    int load_only;
    int result = 0;
    int returned = 0;

    count = GetEnvironmentVariableW(L"RBENCH_HOOK_DLL", given, RB_PATH_MAX);
    if (count == 0) {
        rb_log("hook: RBENCH_HOOK_DLL is not set, no hook is started");
        return;
    }
    if (count >= RB_PATH_MAX) {
        rb_log("hook: RBENCH_HOOK_DLL is too long, no hook is started");
        return;
    }
    /* LOAD_WITH_ALTERED_SEARCH_PATH needs a full path. */
    count = GetFullPathNameW(given, RB_PATH_MAX, path, NULL);
    if (count == 0 || count >= RB_PATH_MAX)
        memcpy(path, given, sizeof path);
    attributes = GetFileAttributesW(path);
    if (attributes == INVALID_FILE_ATTRIBUTES || (attributes & FILE_ATTRIBUTE_DIRECTORY) != 0) {
        DWORD error = attributes == INVALID_FILE_ATTRIBUTES ? GetLastError() : ERROR_DIRECTORY;
        rb_line_begin(&line);
        rb_line_str(&line, "hook: no such file, error ");
        rb_line_u64(&line, error);
        rb_line_str(&line, ": ");
        rb_line_wstr(&line, path);
        rb_line_end(&line);
        return;
    }
    count = GetEnvironmentVariableA("RBENCH_HOOK_ENTRY", entry, sizeof entry);
    if (count == 0 || count >= sizeof entry)
        memcpy(entry, "shvi_core_start", sizeof "shvi_core_start");
    load_only = entry[0] == '-' && entry[1] == 0;

    rb_line_begin(&line);
    rb_line_str(&line, "hook: loading ");
    rb_line_wstr(&line, path);
    rb_line_end(&line);
    module = LoadLibraryExW(path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (module == NULL) {
        DWORD error = GetLastError();
        rb_line_begin(&line);
        rb_line_str(&line, "hook: not loaded, LoadLibraryExW error ");
        rb_line_u64(&line, error);
        rb_line_end(&line);
        return;
    }
    rb_line_begin(&line);
    rb_line_str(&line, "hook: loaded at ");
    rb_line_hex(&line, (ULONG_PTR)module);
    if (load_only)
        rb_line_str(&line, ", no start call asked");
    rb_line_end(&line);
    if (load_only)
        return;

    start = GetProcAddress(module, entry);
    if (start == NULL) {
        DWORD error = GetLastError();
        rb_line_begin(&line);
        rb_line_str(&line, "hook: not started, no export ");
        rb_line_str(&line, entry);
        rb_line_str(&line, ", GetProcAddress error ");
        rb_line_u64(&line, error);
        rb_line_end(&line);
        return;
    }
    rb_line_begin(&line);
    rb_line_str(&line, "hook: calling ");
    rb_line_str(&line, entry);
    rb_line_end(&line);

    before = rb_qpc();
    __try {
        result = ((int (__cdecl *)(void))start)();
        returned = 1;
    } __except (hook_fault(GetExceptionInformation())) {
        returned = 0;
    }
    rb_line_begin(&line);
    rb_line_str(&line, "hook: ");
    rb_line_str(&line, entry);
    if (returned) {
        rb_line_str(&line, " returned ");
        rb_line_i64(&line, result);
        rb_line_str(&line, " after ");
        rb_line_i64(&line, (rb_qpc() - before) * 1000 / s_hz);
        rb_line_str(&line, " ms");
    } else {
        rb_line_str(&line, " raised exception ");
        rb_line_hex(&line, s_fault_code);
        rb_line_str(&line, " at ");
        rb_line_hex(&line, (ULONG_PTR)s_fault_address);
        rb_line_str(&line, "; the hook is not started");
    }
    rb_line_end(&line);
}

/* ---- the real controller on index 0 ---- */

static LONGLONG s_probe_at;
static LONG s_present_logged = -1;

/* While no real controller answers, XInput calls for index 0 stay away from
   the real DLL (see virtual_state in proxy.c) and this thread asks it, once
   a second, as the runners themselves do for empty slots. A controller that
   is there is asked by the callers, who also notice when it goes. */
static void watch_real(LONGLONG now, int keys_busy)
{
    if (!rb_real_present && now >= s_probe_at && (!keys_busy || now >= s_probe_at + 5 * s_hz)) {
        XSTATE state;
        if (((FN_STATE)rb_real[FN_GET_STATE])(0, &state) == ERROR_SUCCESS)
            InterlockedExchange(&rb_real_present, 1);
        s_probe_at = rb_qpc() + s_hz;
    }
    if (rb_real_present != s_present_logged) {
        s_present_logged = rb_real_present;
        rb_log(s_present_logged ? "real: a controller answers on index 0, the virtual controller is merged into it"
                                : "real: no controller on index 0, the virtual controller stands alone");
    }
}

/* ---- key presses ---- */

typedef struct {
    const char *name;
    const char *does;
    WORD button;
    int x;
    int y;
} RB_KEY;

static const RB_KEY s_keys[] = {
    { "Enter", "button A", XPAD_A, 0, 0 },
    { "Esc", "button START", XPAD_START, 0, 0 },
    { "Backspace", "button B", XPAD_B, 0, 0 },
    { "J", "right stick left", 0, -1, 0 },
    { "L", "right stick right", 0, 1, 0 },
    { "I", "right stick up", 0, 0, 1 },
    { "K", "right stick down", 0, 0, -1 },
};

#define PRESS_MAX 32

typedef struct {
    int used;
    int down;
    int edge;           /* 1 went down, 2 went up, in the pass just made */
    int key;
    ULONG line;
    LONGLONG down_at;
    LONGLONG up_at;
    LONGLONG hold;
    ULONGLONG calls;    /* rb_state_calls when the key went down */
} RB_PRESS;

static RB_PRESS s_press[PRESS_MAX];

static void publish(void)
{
    ULONG64 word = 0;
    int left = 0, right = 0, up = 0, down = 0;
    int i;

    for (i = 0; i < PRESS_MAX; i++) {
        const RB_KEY *key;
        if (!s_press[i].used || !s_press[i].down)
            continue;
        key = &s_keys[s_press[i].key];
        word |= key->button;
        left |= key->x < 0;
        right |= key->x > 0;
        up |= key->y > 0;
        down |= key->y < 0;
    }
    /* Opposite keys held together cancel, as on the keyboard they stand for. */
    if (left || right) {
        SHORT value = (SHORT)(left && right ? 0 : left ? -32768 : 32767);
        word |= RB_V_RX | ((ULONG64)(WORD)value << 32);
    }
    if (up || down) {
        SHORT value = (SHORT)(up && down ? 0 : up ? 32767 : -32768);
        word |= RB_V_RY | ((ULONG64)(WORD)value << 48);
    }
    InterlockedExchange64(&rb_virtual_word, (LONG64)word);
}

/* Moves every press whose time has come, and returns the time of the next
   edge. The new state is published before anything is written to the log. */
static LONGLONG update_presses(LONGLONG now, int *busy)
{
    LONGLONG next = MAXLONGLONG;
    int changed = 0;
    int i;

    *busy = 0;
    for (i = 0; i < PRESS_MAX; i++) {
        RB_PRESS *press = &s_press[i];
        LONGLONG edge;
        if (!press->used)
            continue;
        if (!press->down && now >= press->down_at) {
            /* The key comes up 'hold' after the moment it was due, which keeps
               the presses of lines read together in step (J then L: left,
               then right, with nothing between). A press that is late still
               stays down long enough for an 8 ms poll to see it. */
            LONGLONG seen = press->hold < s_hz / 50 ? press->hold : s_hz / 50;
            press->down = 1;
            press->up_at = press->down_at + press->hold;
            if (press->up_at < now + seen)
                press->up_at = now + seen;
            press->calls = rb_state_calls;
            press->edge = 1;
            changed = 1;
        } else if (press->down && now >= press->up_at) {
            press->down = 0;
            press->edge = 2;
            changed = 1;
            continue;
        }
        edge = press->down ? press->up_at : press->down_at;
        if (edge < next)
            next = edge;
        if (press->down || edge - now < s_hz / 10)
            *busy = 1;
    }
    if (!changed)
        return next;
    publish();
    for (i = 0; i < PRESS_MAX; i++) {
        RB_PRESS *press = &s_press[i];
        RB_LINE line;
        if (!press->used || press->edge == 0)
            continue;
        rb_line_begin_at(&line, now);
        rb_line_str(&line, press->edge == 1 ? "keys: down " : "keys: up ");
        rb_line_str(&line, s_keys[press->key].name);
        rb_line_str(&line, " (line ");
        rb_line_u64(&line, press->line);
        rb_line_str(&line, ")");
        if (press->edge == 2) {
            /* Tells whether the program was polling the controller while the key was down. */
            rb_line_str(&line, ", seen by ");
            rb_line_u64(&line, rb_state_calls - press->calls);
            rb_line_str(&line, " get-state calls");
            press->used = 0;
        }
        rb_line_end(&line);
        press->edge = 0;
    }
    return next;
}

/* ---- key lines ---- */

static ULONG s_line_number;

static int is_blank(char c)
{
    return c == ' ' || c == '\t';
}

/* Seconds as a plain decimal number, up to an hour, into microseconds. */
static int parse_seconds(const char *text, const char *end, LONGLONG *micro)
{
    LONGLONG whole = 0;
    LONGLONG part = 0;
    LONGLONG scale = 100000;
    int digits = 0;

    for (; text < end && *text >= '0' && *text <= '9'; text++, digits++) {
        if (whole <= 3600)
            whole = whole * 10 + (*text - '0');
    }
    if (text < end && *text == '.') {
        for (text++; text < end && *text >= '0' && *text <= '9'; text++, digits++) {
            part += (*text - '0') * scale;
            scale /= 10;
        }
    }
    if (text != end || digits == 0 || whole > 3600)
        return 0;
    *micro = whole * 1000000 + part;
    return 1;
}

static int same_word(const char *text, const char *end, const char *name)
{
    for (; text < end && *name != 0; text++, name++) {
        char a = *text, b = *name;
        if (a >= 'A' && a <= 'Z')
            a = (char)(a + 32);
        if (b >= 'A' && b <= 'Z')
            b = (char)(b + 32);
        if (a != b)
            return 0;
    }
    return text == end && *name == 0;
}

/* One complete line, without its line end: <Key> [<hold seconds> [<delay seconds>]]. */
static void play_line(const char *text, const char *end, LONGLONG now, int starts_file)
{
    const char *word[4];
    const char *word_end[4];
    const char *problem = NULL;
    LONGLONG hold = 150000;
    LONGLONG delay = 0;
    RB_LINE line;
    char shown[80];
    size_t shown_length = 0;
    int words = 0;
    int key = -1;
    int slot = -1;
    int i;

    if (starts_file && end - text >= 3 && (BYTE)text[0] == 0xEF && (BYTE)text[1] == 0xBB && (BYTE)text[2] == 0xBF)
        text += 3;
    if (end > text && end[-1] == '\r')
        end--;
    while (text < end && is_blank(*text))
        text++;
    while (end > text && is_blank(end[-1]))
        end--;
    if (text == end)
        return;
    s_line_number++;

    for (i = 0; text + i < end && shown_length < sizeof shown - 1; i++) {
        char c = text[i];
        shown[shown_length++] = (c >= 0x20 && c < 0x7F && c != '"') ? c : '?';
    }
    shown[shown_length] = 0;

    {
        const char *at = text;
        while (at < end && words < 4) {
            word[words] = at;
            while (at < end && !is_blank(*at))
                at++;
            word_end[words++] = at;
            while (at < end && is_blank(*at))
                at++;
        }
    }
    for (i = 0; i < (int)ARRAYSIZE(s_keys); i++) {
        if (same_word(word[0], word_end[0], s_keys[i].name))
            key = i;
    }
    if (key < 0)
        problem = "not a key line (unknown key)";
    else if (words > 3)
        problem = "not a key line (too many fields)";
    else if (words >= 2 && (!parse_seconds(word[1], word_end[1], &hold) || hold == 0))
        problem = "not a key line (hold must be seconds above 0, at most 3600)";
    else if (words >= 3 && !parse_seconds(word[2], word_end[2], &delay))
        problem = "not a key line (delay must be seconds, at most 3600)";
    if (problem == NULL) {
        for (i = 0; i < PRESS_MAX && slot < 0; i++) {
            if (!s_press[i].used)
                slot = i;
        }
        if (slot < 0)
            problem = "dropped: too many presses are waiting";
    }

    rb_line_begin_at(&line, now);
    rb_line_str(&line, "keys: line ");
    rb_line_u64(&line, s_line_number);
    rb_line_str(&line, " \"");
    rb_line_str(&line, shown);
    rb_line_str(&line, "\": ");
    if (problem != NULL) {
        rb_line_str(&line, problem);
        rb_line_str(&line, ", skipped");
        rb_line_end(&line);
        rb_key_lines_skipped++;
        return;
    }
    rb_line_str(&line, s_keys[key].does);
    rb_line_str(&line, ", hold ");
    rb_line_seconds(&line, hold);
    rb_line_str(&line, " s, delay ");
    rb_line_seconds(&line, delay);
    rb_line_str(&line, " s");
    rb_line_end(&line);
    rb_key_lines_played++;

    s_press[slot].used = 1;
    s_press[slot].down = 0;
    s_press[slot].edge = 0;
    s_press[slot].key = key;
    s_press[slot].line = s_line_number;
    s_press[slot].down_at = now + delay * s_hz / 1000000;
    s_press[slot].hold = hold * s_hz / 1000000;
    if (s_press[slot].hold < 1)
        s_press[slot].hold = 1;
    s_press[slot].up_at = 0;
}

/* ---- following the keys file ---- */

#define CHUNK 4096
#define READS_PER_POLL 16
#define SAME_FILE_EVERY 25      /* polls between two checks that the name still means the open file */

static WCHAR s_keys_path[RB_PATH_MAX];
static HANDLE s_keys_file = INVALID_HANDLE_VALUE;
static LONGLONG s_offset;       /* first byte not yet played; the start of a line */
static LONGLONG s_seen_size;    /* file size when it was last read */
static int s_skipping;          /* inside a line too long to be a key line */
static DWORD s_identity[3];
static DWORD s_open_error;
static ULONG s_polls;
static char s_chunk[CHUNK];

static HANDLE open_keys_file(void)
{
    /* Shared in every way: the harness may append to, replace or delete the file at any time. */
    return CreateFileW(s_keys_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                       NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
}

static int identity_of(HANDLE file, DWORD identity[3])
{
    BY_HANDLE_FILE_INFORMATION information;
    if (!GetFileInformationByHandle(file, &information))
        return 0;
    identity[0] = information.dwVolumeSerialNumber;
    identity[1] = information.nFileIndexHigh;
    identity[2] = information.nFileIndexLow;
    return 1;
}

static void from_the_start(void)
{
    s_offset = 0;
    s_seen_size = -1;
    s_skipping = 0;
    s_line_number = 0;
}

static void take_file(HANDLE file, const char *message)
{
    if (s_keys_file != INVALID_HANDLE_VALUE)
        CloseHandle(s_keys_file);
    s_keys_file = file;
    if (!identity_of(file, s_identity))
        memset(s_identity, 0, sizeof s_identity);
    from_the_start();
    rb_log(message);
}

static void leave_file(const char *message)
{
    CloseHandle(s_keys_file);
    s_keys_file = INVALID_HANDLE_VALUE;
    rb_log(message);
}

static void read_new_lines(LONGLONG size)
{
    int reads = 0;

    for (;;) {
        /* One byte back, to see that the line played last still ends there:
           if not, the file was written anew without getting shorter. */
        int look_back = s_offset > 0 && !s_skipping;
        LONGLONG from = s_offset - look_back;
        OVERLAPPED where;
        DWORD got = 0;
        LONGLONG now;
        const char *at;
        const char *end;
        const char *first;

        /* A file that grew by megabytes is read over several polls, so that
           the keys already down still come up on time. */
        if (++reads > READS_PER_POLL) {
            s_seen_size = -1;
            return;
        }
        memset(&where, 0, sizeof where);
        where.Offset = (DWORD)from;
        where.OffsetHigh = (DWORD)(from >> 32);
        if (!ReadFile(s_keys_file, s_chunk, CHUNK, &got, &where) || got == 0)
            break;
        now = rb_qpc();     /* the moment the lines of this read count from */
        at = s_chunk;
        end = s_chunk + got;
        if (look_back) {
            if (*at != '\n') {
                rb_log("keys: the file was rewritten, reading it from the start");
                from_the_start();
                continue;
            }
            at++;
        }
        first = at;
        while (at < end) {
            const char *line_end = memchr(at, '\n', (size_t)(end - at));
            if (line_end == NULL)
                break;
            if (s_skipping)
                s_skipping = 0;
            else
                play_line(at, line_end, now, s_offset == 0);
            s_offset += line_end + 1 - at;
            at = line_end + 1;
        }
        if (got < CHUNK)
            break;      /* the end of the file; an unfinished line waits for its end */
        if (at == first) {
            /* A whole buffer without a line end. */
            if (!s_skipping) {
                rb_log("keys: a line is too long to be a key line, skipped");
                rb_key_lines_skipped++;
                s_skipping = 1;
            }
            s_offset += end - at;
        }
    }
    s_seen_size = size;
}

static void poll_keys_file(void)
{
    FILE_STANDARD_INFO standing;
    LONGLONG size;

    s_polls++;
    if (s_keys_file == INVALID_HANDLE_VALUE) {
        HANDLE file = open_keys_file();
        if (file == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            if (error != s_open_error) {
                RB_LINE line;
                s_open_error = error;
                rb_line_begin(&line);
                rb_line_str(&line, "keys: waiting for the file, CreateFileW error ");
                rb_line_u64(&line, error);
                rb_line_end(&line);
            }
            return;
        }
        s_open_error = 0;
        take_file(file, "keys: file opened");
    } else if (s_polls % SAME_FILE_EVERY == 0) {
        HANDLE file = open_keys_file();
        if (file == INVALID_HANDLE_VALUE) {
            DWORD error = GetLastError();
            /* Any other error (a sharing violation, say) tells nothing about the open file. */
            if (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND) {
                leave_file("keys: the file is gone, waiting for a new one");
                return;
            }
        } else {
            DWORD identity[3];
            if (identity_of(file, identity) && memcmp(identity, s_identity, sizeof identity) != 0)
                take_file(file, "keys: the file was replaced, reading the new one from the start");
            else
                CloseHandle(file);
        }
    }

    if (!GetFileInformationByHandleEx(s_keys_file, FileStandardInfo, &standing, sizeof standing)) {
        leave_file("keys: the open file no longer answers, opening it again");
        return;
    }
    if (standing.DeletePending || standing.NumberOfLinks == 0) {
        /* Closing lets the name go, so that a new file can take it. */
        leave_file("keys: the file was deleted, waiting for a new one");
        return;
    }
    size = standing.EndOfFile.QuadPart;
    if (size < s_offset) {
        rb_log("keys: the file got shorter, reading it from the start");
        from_the_start();
    }
    if (size != s_seen_size)
        read_new_lines(size);
}

/* ---- the loop ---- */

static HANDLE s_timer;

static void sleep_ticks(LONGLONG ticks)
{
    LARGE_INTEGER due;
    LONGLONG units = ticks * 10000000 / s_hz;     /* 100 ns */

    if (units <= 0)
        return;
    due.QuadPart = -units;
    if (s_timer != NULL && SetWaitableTimer(s_timer, &due, 0, NULL, NULL, FALSE)
        && WaitForSingleObject(s_timer, INFINITE) == WAIT_OBJECT_0)
        return;
    Sleep((DWORD)((units + 9999) / 10000));
}

static void follow_keys(void)
{
    const LONGLONG poll = s_hz / 100;     /* 10 ms */
    const char *timer_kind = "high-resolution timer";
    RB_LINE line;
    DWORD count;

    count = GetEnvironmentVariableW(L"RBENCH_KEYS_FILE", s_keys_path, RB_PATH_MAX);
    if (count == 0 || count >= RB_PATH_MAX) {
        rb_log("keys: RBENCH_KEYS_FILE is empty or too long; the virtual controller stays at rest");
        s_keys_path[0] = 0;
    }
    /* A timer of this kind is exact without changing the process's timer
       resolution, which the title's frame pacing may depend on. */
    s_timer = CreateWaitableTimerExW(NULL, NULL, 0x00000002 /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */, TIMER_ALL_ACCESS);
    if (s_timer == NULL) {
        s_timer = CreateWaitableTimerExW(NULL, NULL, 0, TIMER_ALL_ACCESS);
        timer_kind = s_timer != NULL ? "ordinary timer" : "Sleep";
    }
    if (s_keys_path[0] != 0) {
        rb_line_begin(&line);
        rb_line_str(&line, "keys: following ");
        rb_line_wstr(&line, s_keys_path);
        rb_line_str(&line, ", poll 10 ms, ");
        rb_line_str(&line, timer_kind);
        rb_line_end(&line);
    }
    from_the_start();

    for (;;) {
        LONGLONG now;
        LONGLONG next;
        LONGLONG wait;
        int busy;

        if (s_keys_path[0] != 0)
            poll_keys_file();
        now = rb_qpc();
        next = update_presses(now, &busy);
        rb_log_pending();
        watch_real(now, busy);

        wait = next - rb_qpc();
        if (wait > poll)
            wait = poll;
        sleep_ticks(wait);
    }
}

DWORD WINAPI rb_worker(void *unused)
{
    LARGE_INTEGER hz;
    RB_LINE line;

    UNREFERENCED_PARAMETER(unused);
    QueryPerformanceFrequency(&hz);
    s_hz = hz.QuadPart;

    rb_log_open(0);
    rb_ensure_real();
    rb_line_begin(&line);
    if (rb_real_module != NULL) {
        rb_line_str(&line, "real: loaded ");
        rb_line_wstr(&line, rb_real_path);
        rb_line_str(&line, " at ");
        rb_line_hex(&line, (ULONG_PTR)rb_real_module);
    } else {
        rb_line_str(&line, "real: NOT loaded, error ");
        rb_line_u64(&line, rb_real_error);
        rb_line_str(&line, ": ");
        rb_line_wstr(&line, rb_real_path);
        rb_line_str(&line, "; XInput calls report no controller");
    }
    rb_line_end(&line);
    if (rb_virtual)
        watch_real(rb_qpc(), 0);

    start_hook();

    if (rb_virtual)
        follow_keys();
    rb_log_pending();
    return 0;
}
