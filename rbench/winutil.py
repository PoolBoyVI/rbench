# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""ctypes helpers for Windows: clocks, processes, tokens, private folders, windows, power, machine, graphics card and
display state.

Everything here is read-only towards the system except the functions whose
name says otherwise (post_close, terminate_pid, set_foreground, keep_awake,
make_private_folder, protect_private_folder, set_folder_dacl).
"""
import ctypes
import ctypes.wintypes as wt
import datetime
import itertools
import os
import subprocess
import threading
import time
import uuid

from . import display

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

CREATE_NO_WINDOW = 0x08000000
STILL_ACTIVE = 259
WM_SYSCOMMAND = 0x0112
SC_CLOSE = 0xF060

_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102
_FILETIME_UNIX_EPOCH = 116444736000000000

kernel32.QueryPerformanceCounter.argtypes = [ctypes.POINTER(ctypes.c_int64)]
kernel32.QueryPerformanceFrequency.argtypes = [ctypes.POINTER(ctypes.c_int64)]
kernel32.GetSystemTimePreciseAsFileTime.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
kernel32.GetSystemTimePreciseAsFileTime.restype = None
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.GetCurrentProcess.restype = wt.HANDLE
kernel32.GetSystemTimes.argtypes = [ctypes.POINTER(ctypes.c_uint64)] * 3
kernel32.SetThreadExecutionState.argtypes = [wt.DWORD]
kernel32.SetThreadExecutionState.restype = wt.DWORD
kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
kernel32.CreateJobObjectW.restype = wt.HANDLE
kernel32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
kernel32.IsProcessInJob.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.BOOL)]
advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
advapi32.GetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
                                         ctypes.POINTER(wt.DWORD)]

_WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindow.argtypes = [wt.HWND]
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]


# ---------------------------------------------------------------- clocks

def qpc():
    """Raw QueryPerformanceCounter ticks: the clock of the plugin and of PresentMon."""
    value = ctypes.c_int64()
    kernel32.QueryPerformanceCounter(ctypes.byref(value))
    return value.value


def qpc_hz():
    value = ctypes.c_int64()
    kernel32.QueryPerformanceFrequency(ctypes.byref(value))
    return value.value


def _filetime_now():
    value = ctypes.c_uint64()
    kernel32.GetSystemTimePreciseAsFileTime(ctypes.byref(value))
    return value.value


def filetime_to_datetime(filetime):
    micro = (filetime - _FILETIME_UNIX_EPOCH) // 10
    return datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(microseconds=micro)


def utc_now():
    return filetime_to_datetime(_filetime_now())


def utc_iso(moment=None, micro=False):
    """2026-12-15T06:15:00Z, or with six decimals when micro is true."""
    moment = moment or utc_now()
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ" if micro else "%Y-%m-%dT%H:%M:%SZ")


def utc_stamp(moment=None):
    """20261215T061500Z: the time part of a run id."""
    return (moment or utc_now()).strftime("%Y%m%dT%H%M%SZ")


def clock_pair():
    """One QPC-to-UTC pair. The two clocks are read back to back several times
    and the tightest reading wins, so the pair is good to a few microseconds."""
    best = None
    for _ in range(5):
        before = qpc()
        filetime = _filetime_now()
        after = qpc()
        if best is None or after - before < best[0]:
            best = (after - before, (before + after) // 2, filetime)
    return {"qpc": best[1], "utc": utc_iso(filetime_to_datetime(best[2]), micro=True)}


# ---------------------------------------------------------------- privileges

_TOKEN_QUERY = 0x0008
_TOKEN_GROUPS = 2
_TOKEN_ELEVATION_TYPE = 18
_TOKEN_ELEVATION = 20
_TOKEN_INTEGRITY_LEVEL = 25
_SE_GROUP_ENABLED = 0x00000004
_SE_GROUP_USE_FOR_DENY_ONLY = 0x00000010
ADMINISTRATORS_SID = "S-1-5-32-544"
# Mandatory integrity levels: the last sub-authority of the token's label SID.
INTEGRITY_LEVELS = ((0x4000, "system"), (0x3000, "high"), (0x2000, "medium"), (0x1000, "low"), (0, "untrusted"))


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wt.DWORD)]


advapi32.CheckTokenMembership.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(wt.BOOL)]
advapi32.ConvertStringSidToSidW.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]
advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wt.DWORD]
advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wt.DWORD)
advapi32.GetLengthSid.argtypes = [ctypes.c_void_p]
advapi32.GetLengthSid.restype = wt.DWORD
kernel32.LocalFree.argtypes = [ctypes.c_void_p]
kernel32.LocalFree.restype = ctypes.c_void_p


def sid_from_string(text):
    """A SID in a ctypes buffer (kept alive by the caller) from its string form."""
    pointer = ctypes.c_void_p()
    if not advapi32.ConvertStringSidToSidW(text, ctypes.byref(pointer)):
        raise OSError(ctypes.get_last_error(), "ConvertStringSidToSidW failed for %s" % text)
    try:
        size = advapi32.GetLengthSid(pointer)
        buffer = ctypes.create_string_buffer(size)
        ctypes.memmove(buffer, pointer, size)
        return buffer
    finally:
        kernel32.LocalFree(pointer)


def sid_to_string(sid):
    text = wt.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        return None
    try:
        return text.value
    finally:
        kernel32.LocalFree(text)


def _token_information(token, kind):
    """The raw bytes of one TOKEN_INFORMATION_CLASS of an open token, or None."""
    size = wt.DWORD()
    advapi32.GetTokenInformation(token, kind, None, 0, ctypes.byref(size))
    if not size.value:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if not advapi32.GetTokenInformation(token, kind, buffer, size, ctypes.byref(size)):
        return None
    return buffer


def token_integrity(token):
    """The integrity level of an open token: "untrusted", "low", "medium", "high", "system", or None."""
    buffer = _token_information(token, _TOKEN_INTEGRITY_LEVEL)
    if buffer is None:
        return None
    label = _SID_AND_ATTRIBUTES.from_buffer(buffer)
    count = advapi32.GetSidSubAuthorityCount(label.Sid)[0]
    if not count:
        return None
    rid = advapi32.GetSidSubAuthority(label.Sid, count - 1)[0]
    for floor, name in INTEGRITY_LEVELS:
        if rid >= floor:
            return name
    return None


def token_group_state(token, sid_text=ADMINISTRATORS_SID):
    """How an open token holds a group: "enabled", "deny_only" (a filtered or restricted administrator),
    "disabled", "absent", or None when the token cannot be read."""
    buffer = _token_information(token, _TOKEN_GROUPS)
    if buffer is None:
        return None
    count = wt.DWORD.from_buffer(buffer).value
    offset = ctypes.sizeof(ctypes.c_void_p)          # GroupCount, then the array aligned to a pointer
    groups = (_SID_AND_ATTRIBUTES * count).from_buffer(buffer, offset)
    for group in groups:
        if sid_to_string(group.Sid) == sid_text:
            if group.Attributes & _SE_GROUP_USE_FOR_DENY_ONLY:
                return "deny_only"
            return "enabled" if group.Attributes & _SE_GROUP_ENABLED else "disabled"
    return "absent"


def token_elevation_flag(token):
    """TokenElevation of an open token (True, False or None). Alone it does not tell what is needed: a SAFER
    restricted copy of an administrator's token reports 1 and still cannot start a trace session."""
    value = wt.DWORD()
    size = wt.DWORD()
    if not advapi32.GetTokenInformation(token, _TOKEN_ELEVATION, ctypes.byref(value), ctypes.sizeof(value),
                                        ctypes.byref(size)):
        return None
    return bool(value.value)


def elevation_type():
    """How this process came to its rights: "full" (an administrator's, given after Windows' question), "limited" (an
    administrator who was not asked yet) or "default" (nobody is asked: account control is off, or a normal user).
    None when Windows does not tell."""
    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        buffer = _token_information(token, _TOKEN_ELEVATION_TYPE)
        return None if buffer is None else {1: "default", 2: "full", 3: "limited"}.get(
            wt.DWORD.from_buffer(buffer).value)
    finally:
        kernel32.CloseHandle(token)


def is_elevated():
    """True when this process can do what needs an administrator: the Administrators group is enabled in its
    token (CheckTokenMembership; a deny-only group of a filtered or restricted token does not count) and its
    integrity level is high or system. TokenElevation alone is not enough (it says 1 for a SAFER-restricted
    copy of an elevated token, which PresentMon's trace session refuses)."""
    try:
        admins = sid_from_string(ADMINISTRATORS_SID)
        member = wt.BOOL()
        if not advapi32.CheckTokenMembership(None, admins, ctypes.byref(member)) or not member.value:
            return False
        token = wt.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
            return False
        try:
            return token_integrity(token) in ("high", "system")
        finally:
            kernel32.CloseHandle(token)
    except (OSError, ValueError):
        return False


# ---------------------------------------------------------------- private folders (design 2.5)

SYSTEM_SID = "S-1-5-18"
TRUSTED_INSTALLER_SID = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
# OWNER RIGHTS stands for the owner (checked on its own); an entry for CREATOR OWNER on a folder itself grants nobody
# anything (it only shapes what is made inside).
_OWNER_STAND_INS = ("S-1-3-4", "S-1-3-0")
# SIDs that only narrow what a token may do: an app container's package and capability SIDs and the RESTRICTED and
# WRITE RESTRICTED SIDs are checked in a second pass after the user's own SIDs, so their entries let no other account
# in.
_NARROWING_SIDS = ("S-1-15-2-", "S-1-15-3-")
_RESTRICTING_SIDS = ("S-1-5-12", "S-1-5-33")
# This user, SYSTEM and Administrators, full control, passed on to everything made inside; nothing inherited from
# the parent (protected).
PRIVATE_SDDL = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;%s)"
# Rights by which someone could change what is in a folder: add files or folders, write data, extended attributes or
# attributes (a reparse point), delete it or its children, change its permissions or owner, and the generic rights
# that include them.
FOLDER_WRITE_RIGHTS = 0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000
# Rights on a folder on the way by which someone could put another folder in its place or in its child's place:
# delete or rename its children, delete or rename it, change its permissions or owner, all rights.
FOLDER_REPLACE_RIGHTS = 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x10000000
_DELETE = 0x10000
_TOKEN_USER = 1
_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x1
_DACL_SECURITY_INFORMATION = 0x4
_SDDL_REVISION_1 = 1
_INHERIT_ONLY_ACE = 0x08
_ALLOWED_ACE_TYPES = (0x0, 0x9)            # ACCESS_ALLOWED_ACE, ACCESS_ALLOWED_CALLBACK_ACE: mask, then the SID
_DENIED_ACE_TYPES = (0x1, 0x6, 0xA, 0xC)
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
_ERROR_ALREADY_EXISTS = 183


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wt.BOOL)]


advapi32.GetNamedSecurityInfoW.argtypes = [wt.LPCWSTR, ctypes.c_int, wt.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                           ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.c_void_p)]
advapi32.GetNamedSecurityInfoW.restype = wt.DWORD
advapi32.GetAce.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
advapi32.GetAce.restype = wt.BOOL
advapi32.SetFileSecurityW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.c_void_p]
advapi32.SetFileSecurityW.restype = wt.BOOL
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wt.LPCWSTR, wt.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wt.BOOL
advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
    ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.POINTER(wt.LPWSTR), ctypes.c_void_p]
advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wt.BOOL
advapi32.LookupAccountSidW.argtypes = [wt.LPCWSTR, ctypes.c_void_p, wt.LPWSTR, ctypes.POINTER(wt.DWORD), wt.LPWSTR,
                                       ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
advapi32.LookupAccountSidW.restype = wt.BOOL
kernel32.CreateDirectoryW.argtypes = [wt.LPCWSTR, ctypes.c_void_p]
kernel32.CreateDirectoryW.restype = wt.BOOL
kernel32.GetFileAttributesW.argtypes = [wt.LPCWSTR]
kernel32.GetFileAttributesW.restype = wt.DWORD

_user_sid = None


def current_user_sid():
    """The string SID of the user this process runs as (TokenUser)."""
    global _user_sid
    if _user_sid is None:
        token = wt.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
            raise OSError(ctypes.get_last_error(), "OpenProcessToken failed")
        try:
            buffer = _token_information(token, _TOKEN_USER)
            text = sid_to_string(_SID_AND_ATTRIBUTES.from_buffer(buffer).Sid) if buffer is not None else None
        finally:
            kernel32.CloseHandle(token)
        if not text:
            raise OSError(ctypes.get_last_error(), "the user of this process cannot be read")
        _user_sid = text
    return _user_sid


def trusted_sids(user_sid=None):
    """Who may own and change rbench's data folders: this user, SYSTEM, Administrators and TrustedInstaller."""
    return frozenset((user_sid or current_user_sid(), SYSTEM_SID, ADMINISTRATORS_SID, TRUSTED_INSTALLER_SID)
                     + _OWNER_STAND_INS)


def account_name(sid_text):
    """DOMAIN\\name of a SID as this PC names it, else the SID itself."""
    try:
        sid = sid_from_string(sid_text)
    except (OSError, TypeError, ValueError):
        return str(sid_text)
    name, domain = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
    name_size, domain_size, use = wt.DWORD(256), wt.DWORD(256), wt.DWORD()
    if not advapi32.LookupAccountSidW(None, sid, name, ctypes.byref(name_size), domain, ctypes.byref(domain_size),
                                      ctypes.byref(use)) or not name.value:
        return sid_text
    return "%s\\%s" % (domain.value, name.value) if domain.value else name.value


def _private_descriptor(user_sid=None):
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            PRIVATE_SDDL % (user_sid or current_user_sid()), _SDDL_REVISION_1, ctypes.byref(descriptor), None):
        raise OSError(ctypes.get_last_error(), "the private access list could not be made")
    return descriptor


def make_private_folder(path, user_sid=None):
    """Create the folder path with a protected access list: this user, SYSTEM and Administrators only, passed on to
    everything made inside (PRIVATE_SDDL). Missing parents are made as usual (os.makedirs). A folder that exists is
    left as it is. Returns True when it was made here."""
    path = os.path.abspath(path)
    if os.path.isdir(path):
        return False
    parent = os.path.dirname(path)
    if parent and parent != path and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    descriptor = _private_descriptor(user_sid)
    try:
        attributes = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), descriptor, False)
        if not kernel32.CreateDirectoryW(path, ctypes.byref(attributes)):
            error = ctypes.get_last_error()
            if error != _ERROR_ALREADY_EXISTS:
                raise OSError(error, "the folder could not be made", path)
            return False
    finally:
        kernel32.LocalFree(descriptor)
    return True


def folder_dacl(path):
    """The access list of path in SDDL form ("D:..."), to give it back later with set_folder_dacl."""
    descriptor = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    code = advapi32.GetNamedSecurityInfoW(path, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION, None, None,
                                          ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if code != 0:
        raise OSError(code, "the permissions of %s cannot be read" % path)
    try:
        text = wt.LPWSTR()
        if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor, _SDDL_REVISION_1, _DACL_SECURITY_INFORMATION, ctypes.byref(text), None):
            raise OSError(ctypes.get_last_error(), "the permissions of %s cannot be written down" % path)
        try:
            return text.value
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.LocalFree(descriptor)


def set_folder_dacl(path, sddl):
    """Give path the access list sddl ("D:..."). Only path itself changes: what is inside keeps its own list (no walk
    through the folder, which could meet a link)."""
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, _SDDL_REVISION_1,
                                                                         ctypes.byref(descriptor), None):
        raise OSError(ctypes.get_last_error(), "the access list %r cannot be read" % sddl)
    try:
        if not advapi32.SetFileSecurityW(path, _DACL_SECURITY_INFORMATION, descriptor):
            raise OSError(ctypes.get_last_error(), "the permissions of %s could not be set" % path)
    finally:
        kernel32.LocalFree(descriptor)


def protect_private_folder(path, user_sid=None):
    """Give the folder path the private access list of make_private_folder (nothing inherited). Only path itself
    changes (set_folder_dacl)."""
    set_folder_dacl(path, PRIVATE_SDDL % (user_sid or current_user_sid()))


def folder_owner(path):
    """The SID string of the owner of path; None when it has none (a drive without permissions, such as FAT32 or
    exFAT). OSError when it cannot be read."""
    descriptor = ctypes.c_void_p()
    owner = ctypes.c_void_p()
    code = advapi32.GetNamedSecurityInfoW(path, _SE_FILE_OBJECT, _OWNER_SECURITY_INFORMATION, ctypes.byref(owner),
                                          None, None, None, ctypes.byref(descriptor))
    if code != 0:
        raise OSError(code, "the owner of %s cannot be read" % path)
    try:
        return sid_to_string(owner) if owner.value else None
    finally:
        kernel32.LocalFree(descriptor)


def folder_access(path, rights, trusted=None):
    """Who other than trusted (default trusted_sids()) holds any of rights on path itself: SID strings. Entries that
    only pass to what is made inside do not count, nor entries for SIDs that only narrow a token (app container
    package and capability SIDs, RESTRICTED, WRITE RESTRICTED); a folder without an access list (all rights for
    everyone) gives ["everyone"], an allowing entry rbench does not read "an entry of type N". OSError when the list
    cannot be read."""
    trusted = trusted_sids() if trusted is None else trusted
    descriptor = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    code = advapi32.GetNamedSecurityInfoW(path, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION, None, None,
                                          ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if code != 0:
        raise OSError(code, "the permissions of %s cannot be read" % path)
    try:
        if not dacl.value:
            return ["everyone"]
        count = ctypes.cast(dacl.value + 4, ctypes.POINTER(wt.WORD))[0]       # ACL: revision, -, size, count
        found = []
        for index in range(count):
            ace = ctypes.c_void_p()
            if not advapi32.GetAce(dacl, index, ctypes.byref(ace)):
                raise OSError(ctypes.get_last_error(), "the permissions of %s cannot be read" % path)
            header = ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte))
            kind, flags = header[0], header[1]
            if kind in _DENIED_ACE_TYPES or flags & _INHERIT_ONLY_ACE:
                continue
            if kind not in _ALLOWED_ACE_TYPES:
                found.append("an entry of type %d" % kind)
                continue
            mask = ctypes.cast(ace.value + 4, ctypes.POINTER(wt.DWORD))[0]
            sid = sid_to_string(ctypes.c_void_p(ace.value + 8)) or "an unreadable SID"
            if sid.startswith(_NARROWING_SIDS) or sid in _RESTRICTING_SIDS:
                continue
            if mask & rights and sid not in trusted and sid not in found:
                found.append(sid)
        return found
    finally:
        kernel32.LocalFree(descriptor)


def is_reparse_point(path):
    """True when path is a junction, a symbolic link or another reparse point (a mounted folder)."""
    attributes = kernel32.GetFileAttributesW(path)
    return attributes != _INVALID_FILE_ATTRIBUTES and bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def _names(sids):
    return ", ".join(sid if sid == "everyone" or sid.startswith("an ") else account_name(sid) for sid in sids)


def private_path_problems(path, leaf_rights=FOLDER_WRITE_RIGHTS, trusted=None):
    """Why someone other than trusted (this user, SYSTEM, Administrators, TrustedInstaller) could change what is in
    the folder path or put another folder in its place, one plain sentence each ([] when nobody can). Every folder
    that exists from the drive down to path is checked: it must be no junction or link, belong to the trusted, and
    give nobody else a right to delete, rename or re-permission it or its children (FOLDER_REPLACE_RIGHTS; a drive
    root cannot be renamed, so its delete right does not count). path itself, when it exists, must give nobody else
    leaf_rights (default: any write right; 0 checks only its kind and owner)."""
    trusted = trusted_sids() if trusted is None else trusted
    path = os.path.abspath(path)
    chain = [path]
    while os.path.dirname(chain[-1]) != chain[-1]:
        chain.append(os.path.dirname(chain[-1]))
    problems = []
    for folder in reversed(chain):
        if not os.path.lexists(folder):
            break
        if is_reparse_point(folder):
            problems.append("%s is a junction or a link, so it can be pointed elsewhere" % folder)
            continue
        root = os.path.dirname(folder) == folder
        rights = leaf_rights if folder == path else FOLDER_REPLACE_RIGHTS & ~(_DELETE if root else 0)
        try:
            owner = folder_owner(folder)
            others = folder_access(folder, rights, trusted) if rights else []
        except OSError as error:
            problems.append("the permissions of %s cannot be read (%s)" % (folder, error.strerror or error))
            continue
        if owner is None:
            problems.append("%s has no owner and no permissions (a drive formatted as FAT32 or exFAT, for example)"
                            % folder)
            continue
        if owner not in trusted:
            problems.append("%s belongs to %s" % (folder, account_name(owner)))
        if others and folder == path:
            problems.append("%s lets %s change what is in it" % (folder, _names(others)))
        elif others:
            problems.append("%s lets %s delete, rename or change the permissions of it or of what is in it"
                            % (folder, _names(others)))
    return problems


# ---------------------------------------------------------------- processes

class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD), ("szExeFile", wt.WCHAR * 260)]


kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]


def list_processes():
    """Every process as {"pid", "ppid", "name"}; name is the exe file name."""
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE_VALUE:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
    found = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found.append({"pid": entry.th32ProcessID, "ppid": entry.th32ParentProcessID,
                          "name": entry.szExeFile})
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def processes_named(names, processes=None):
    """The processes whose exe name is one of names (letter case ignored)."""
    wanted = {name.lower() for name in names}
    return [p for p in (processes if processes is not None else list_processes())
            if p["name"].lower() in wanted]


def _open(pid, access):
    handle = kernel32.OpenProcess(access, False, int(pid))
    return handle or None


def pid_alive(pid):
    if not pid:
        return False
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE)
    if handle is None:
        # Access denied means it exists; anything else means it does not.
        return ctypes.get_last_error() == 5
    try:
        return kernel32.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def process_image(pid):
    """Full path of the process's exe, or None when it cannot be read."""
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return None
    try:
        size = wt.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value
        return None
    finally:
        kernel32.CloseHandle(handle)


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


def process_memory(pid):
    """{"working_set", "private"} of a process in bytes (what Task Manager shows as its memory and its commit
    size), or None when it cannot be read (the process is gone or has more rights than this one)."""
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return None
    try:
        counters = _PROCESS_MEMORY_COUNTERS_EX()
        counters.cb = ctypes.sizeof(counters)
        kernel32.K32GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS_EX),
                                                     wt.DWORD]
        kernel32.K32GetProcessMemoryInfo.restype = wt.BOOL
        if not kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return None
        return {"working_set": int(counters.WorkingSetSize), "private": int(counters.PrivateUsage)}
    finally:
        kernel32.CloseHandle(handle)


def process_start_time(pid):
    """Creation time of the process as a FILETIME number, or None. With the
    process id it names one process for good: ids are reused, this pair is not."""
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return None
    try:
        times = [ctypes.c_uint64() for _ in range(4)]
        if kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return times[0].value
        return None
    finally:
        kernel32.CloseHandle(handle)


def process_cpu_seconds(pid):
    """Processor time the process has used so far (kernel plus user) in seconds, or None when it cannot be read."""
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return None
    try:
        times = [ctypes.c_uint64() for _ in range(4)]
        if kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return round((times[2].value + times[3].value) / 1e7, 3)
        return None
    finally:
        kernel32.CloseHandle(handle)


PRIORITY_NAMES = {0x40: "idle", 0x4000: "below normal", 0x20: "normal", 0x8000: "above normal", 0x80: "high",
                  0x100: "realtime"}


def process_priority(pid):
    """The priority class of a process in Task Manager's words ("normal", "high", ...), or None."""
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return None
    try:
        kernel32.GetPriorityClass.argtypes = [wt.HANDLE]
        kernel32.GetPriorityClass.restype = wt.DWORD
        value = kernel32.GetPriorityClass(handle)
        return PRIORITY_NAMES.get(value, "class 0x%x" % value) if value else None
    finally:
        kernel32.CloseHandle(handle)


class _POWER_THROTTLING(ctypes.Structure):
    _fields_ = [("Version", wt.ULONG), ("ControlMask", wt.ULONG), ("StateMask", wt.ULONG)]


def run_at_full_speed(process_handle):
    """Tell Windows never to slow this process to save power (its "efficiency mode", which a laptop may give to
    a program without a window). True when Windows took it; best effort, never raises."""
    try:
        state = _POWER_THROTTLING(1, 0x1, 0)     # control the execution speed, and leave it unthrottled
        kernel32.SetProcessInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
        kernel32.SetProcessInformation.restype = wt.BOOL
        return bool(kernel32.SetProcessInformation(wt.HANDLE(int(process_handle)), 4, ctypes.byref(state),
                                                   ctypes.sizeof(state)))
    except Exception:
        return False


def wait_pid(pid, timeout_s):
    """True when the process has ended within the time (or was already gone)."""
    handle = _open(pid, _SYNCHRONIZE)
    if handle is None:
        return ctypes.get_last_error() != 5
    try:
        return kernel32.WaitForSingleObject(handle, int(max(0.0, timeout_s) * 1000)) == _WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


def terminate_pid(pid, exit_code=1):
    """TerminateProcess. True when the call was accepted."""
    handle = _open(pid, _PROCESS_TERMINATE)
    if handle is None:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, exit_code))
    finally:
        kernel32.CloseHandle(handle)


def path_is_under(path, folder):
    """True when path lies inside folder (both made absolute, letter case ignored)."""
    if not path or not folder:
        return False
    path = os.path.normcase(os.path.abspath(path))
    folder = os.path.normcase(os.path.abspath(folder)).rstrip("\\") + "\\"
    return path.startswith(folder)


# ---------------------------------------------------------------- job object

class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


def kill_on_close_job():
    """A job object whose processes Windows ends when the last handle to it
    closes, which happens when this process dies in any way. Returns the handle
    or None. The handle is not inherited, so only this process holds it."""
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        kernel32.CloseHandle(job)
        return None
    return job


def assign_to_job(job, process_handle):
    return bool(job and kernel32.AssignProcessToJobObject(job, wt.HANDLE(int(process_handle))))


def in_job(job, pid):
    """Whether a process is in this job object: one that was put there, or whatever that one and its children have
    started since, also when the one in between is gone. False without a job, and when Windows does not say."""
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION) if job else None
    if handle is None:
        return False
    try:
        inside = wt.BOOL()
        return bool(kernel32.IsProcessInJob(handle, job, ctypes.byref(inside)) and inside.value)
    finally:
        kernel32.CloseHandle(handle)


def close_handle(handle):
    if handle:
        kernel32.CloseHandle(handle)


# ---------------------------------------------------------------- windows

_HELPER_WINDOW = 0x80 | 0x20 | 0x08000000       # a tool window, one that clicks go through, one that cannot be activated


def windows_of(pid):
    """Visible top-level windows without an owner that belong to the process, as (hwnd, area): the largest first,
    and after all others the windows a program makes only to help its own (a black area behind the game that is larger
    than the game's window, for example). Taking such a one for the game's window puts it in front of the game."""
    found, helpers = [], set()

    def visit(hwnd, _):
        owner_pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
        if owner_pid.value == pid and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            found.append((hwnd, max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)))
            if user32.GetWindowLongW(hwnd, -20) & _HELPER_WINDOW:
                helpers.add(hwnd)
        return True

    user32.EnumWindows(_WNDENUMPROC(visit), 0)
    found.sort(key=lambda item: (item[0] in helpers, -item[1]))
    return found


def find_main_window(pid):
    """The process's main window, found by process id (the caption of a runner's
    window changes every few seconds, so it cannot be found by its text)."""
    windows = windows_of(pid)
    return windows[0][0] if windows else None


def open_box(pid):
    """The title of a box that the process shows (a message box: a window of Windows' own dialog class), or None."""
    found = []

    def visit(hwnd, _):
        name = ctypes.create_unicode_buffer(16)
        if user32.IsWindowVisible(hwnd) and _window_pid(hwnd) == pid and user32.GetClassNameW(hwnd, name, 16) \
                and name.value == "#32770":
            found.append(window_text(hwnd))
        return True

    user32.EnumWindows(_WNDENUMPROC(visit), 0)
    return found[0] if found else None


def is_window(hwnd):
    return bool(hwnd) and bool(user32.IsWindow(hwnd))


def window_text(hwnd):
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buffer, 256)
    return buffer.value


def post_close(hwnd):
    """Post WM_SYSCOMMAND / SC_CLOSE: the one close message all three source
    runners treat as "the window was closed"."""
    return bool(user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_CLOSE, 0))


def set_foreground(hwnd):
    """Ask Windows to bring the window to the front. Returns (call accepted,
    window is the foreground window afterwards)."""
    accepted = bool(user32.SetForegroundWindow(hwnd))
    time.sleep(0.05)
    return accepted, user32.GetForegroundWindow() == hwnd


def is_foreground(hwnd):
    return user32.GetForegroundWindow() == hwnd


user32.IsIconic.argtypes = [wt.HWND]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND] + [ctypes.c_int] * 4 + [wt.UINT]
user32.ShowWindowAsync.argtypes = [wt.HWND, ctypes.c_int]
_TOPMOST, _SEE_THROUGH, _LAYERED = 0x8, 0x20, 0x80000


def raise_window(hwnd):
    """Put the window above the others, which being the window in front does not promise, and ask for the front."""
    topmost = user32.GetWindowLongW(hwnd, -20) & _TOPMOST
    for place in (-1,) if topmost else (-1, -2):                # topmost, and then an ordinary window again
        user32.SetWindowPos(hwnd, place, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x4000)     # its size and place stay
    return set_foreground(hwnd)[1]


def bring_back(hwnd):
    """Show a window that may be minimised, and ask for the front."""
    if user32.IsIconic(hwnd):
        user32.ShowWindowAsync(hwnd, 9)
    return set_foreground(hwnd)[1]


def show_window_again(hwnd, wait_s=1.0):
    """Minimise the window, show it again and ask for the front."""
    user32.ShowWindowAsync(hwnd, 6)
    time.sleep(wait_s)
    user32.ShowWindowAsync(hwnd, 9)
    time.sleep(wait_s / 2)
    return set_foreground(hwnd)[1]


def _window_pid(hwnd):
    owner_pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
    return owner_pid.value


def _window_owner(hwnd):
    pid = _window_pid(hwnd)
    return os.path.basename(process_image(pid) or "") or "process %d" % pid


def _cloaked(hwnd):
    """Whether Windows keeps a visible window off the screen (another desktop, a suspended app)."""
    value = wt.DWORD()
    try:
        ctypes.WinDLL("dwmapi").DwmGetWindowAttribute(wt.HWND(hwnd), 14, ctypes.byref(value), ctypes.sizeof(value))
    except (OSError, AttributeError):
        return False
    return bool(value.value)


def _windows_above(hwnd):
    """The windows on the screen that lie on this one, the nearest first: (hwnd, style, width and height of the part
    that lies on it)."""
    own, other, looked = wt.RECT(), user32.GetWindow(hwnd, 3), 0        # GW_HWNDPREV: the next one above
    user32.GetWindowRect(hwnd, ctypes.byref(own))
    while other and looked < 500:
        looked += 1
        rect = wt.RECT()
        user32.GetWindowRect(other, ctypes.byref(rect))
        wide = min(own.right, rect.right) - max(own.left, rect.left)
        high = min(own.bottom, rect.bottom) - max(own.top, rect.top)
        if wide > 0 and high > 0 and user32.IsWindowVisible(other) and not user32.IsIconic(other) \
                and not _cloaked(other):
            yield other, user32.GetWindowLongW(other, -20), wide, high
        other = user32.GetWindow(other, 3)


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG), ("planes", wt.WORD), ("bits", wt.WORD),
                ("rest", wt.DWORD * 7)]


_BORDER = 16                    # px: the invisible border of a large window on the next screen reaches over to this one
_LOOK_BYTES = 1 << 22
user32.GetLayeredWindowAttributes.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_ubyte),
                                              ctypes.POINTER(wt.DWORD)]
user32.IsHungAppWindow.argtypes = [wt.HWND]
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]


def _draws_nothing(hwnd):
    """Whether a see-through window has nothing on it, like a tool's overlay that is not open: all of it is black when
    it is drawn alone, both by Windows from what is on the screen (2) and by the program itself (0), because either can
    give black for a window that does show something. When it cannot be told, the window counts as showing something.
    Nothing of the look is kept."""
    alpha, flags = ctypes.c_ubyte(), wt.DWORD()
    if user32.GetLayeredWindowAttributes(hwnd, None, ctypes.byref(alpha), ctypes.byref(flags)) \
            and flags.value & 2 and not alpha.value:
        return True
    return not user32.IsHungAppWindow(hwnd) and all(_black_when_drawn(hwnd, way) for way in (2, 0))


def _black_when_drawn(hwnd, way):
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width < 1 or height < 1 or width * height > 1 << 26:
        return False
    gdi32 = ctypes.WinDLL("gdi32")
    gdi32.CreateCompatibleDC.restype, gdi32.CreateCompatibleDC.argtypes = wt.HDC, [wt.HDC]
    gdi32.CreateDIBSection.restype = wt.HBITMAP
    gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(_BITMAPINFO), wt.UINT, ctypes.POINTER(ctypes.c_void_p),
                                       wt.HANDLE, wt.DWORD]
    gdi32.SelectObject.restype, gdi32.SelectObject.argtypes = wt.HANDLE, [wt.HDC, wt.HANDLE]
    gdi32.DeleteObject.argtypes, gdi32.DeleteDC.argtypes = [wt.HANDLE], [wt.HDC]
    memory, bits = gdi32.CreateCompatibleDC(None), ctypes.c_void_p()
    bitmap = gdi32.CreateDIBSection(memory, ctypes.byref(_BITMAPINFO(40, width, -height, 1, 32)), 0,
                                    ctypes.byref(bits), None, 0) if memory else None
    try:
        if not bitmap:
            return False
        before = gdi32.SelectObject(memory, bitmap)
        drawn = user32.PrintWindow(hwnd, memory, way)
        gdi32.GdiFlush()
        gdi32.SelectObject(memory, before)
        if not drawn:
            return False
        for at in range(0, width * height * 4, _LOOK_BYTES):
            part = ctypes.string_at(bits.value + at, min(_LOOK_BYTES, width * height * 4 - at))
            if any(part[colour::4].count(0) != len(part) // 4 for colour in range(3)):
                return False
        return True
    finally:
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if memory:
            gdi32.DeleteDC(memory)


def covering(hwnd, look_inside=True):
    """The programs (names of their exe files) with a window over this one, so that the screen shows something else
    there: being the window in front does not rule it out. The window's own program does not count. Whether anything is
    on a see-through window takes a look inside it, which costs some milliseconds; without it such windows are left
    out."""
    own, found = _window_pid(hwnd), []
    for other, style, wide, high in _windows_above(hwnd):
        if min(wide, high) <= _BORDER or _window_pid(other) == own:
            continue
        if style & (_SEE_THROUGH | _LAYERED) and (not look_inside or _draws_nothing(other)):
            continue
        name = _window_owner(other)
        if name not in found:
            found.append(name)
    return found


_DESKTOP, _TASKBAR = ("Progman", "WorkerW"), ("Shell_TrayWnd", "Shell_SecondaryTrayWnd")


def who_is_in_front(hwnd):
    """What has the front while this window has not, for a run's log: (words, whether they name another program). A
    program is named by its exe file, and Windows' desktop and taskbar by what they are; it can also be another window
    of this window's own program, or no window at all. A window's text is never read."""
    front = user32.GetForegroundWindow()
    pid = _window_pid(front) if front else 0
    if not pid:
        return "no window", False
    if front == hwnd:
        return "the game again, a moment later", False
    if pid == _window_pid(hwnd):
        return "another window of the runner itself", False
    kind = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(front, kind, 64)
    if kind.value in _DESKTOP:
        return "the desktop", False
    if kind.value in _TASKBAR:
        return "the taskbar", False
    return _window_owner(front), True


def window_state(hwnd):
    """One line for a run's log: what decides whether Windows shows this window's frames, and which windows lie on
    it. Programs are named by their exe file; a window's text is never read."""
    if not is_window(hwnd):
        return "the window is gone"
    words = ["in front" if is_foreground(hwnd) else "not in front"]
    words += [word for word, true in (
        ("hidden", not user32.IsWindowVisible(hwnd)), ("minimised", user32.IsIconic(hwnd)),
        ("cloaked", _cloaked(hwnd))) if true]
    own = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(own))
    width, height = own.right - own.left, own.bottom - own.top
    words.append("%d x %d at %d, %d" % (width, height, own.left, own.top))
    above = []
    for other, style, wide, high in _windows_above(hwnd):
        name = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(other, name, 128)
        above.append("%s (%s%s%s%s) over %.0f %%" % (
            _window_owner(other), name.value, ", topmost" if style & _TOPMOST else "",
            ", see-through" if style & _LAYERED else "", ", clicks go through" if style & _SEE_THROUGH else "",
            100.0 * wide * high / max(1, width * height)))
        if len(above) == 6:
            break
    words.append("above it: %s" % ("; ".join(above) or "nothing"))
    return ", ".join(words)


def foreground_pid():
    """The process id of the window in front, or None when no window is in front."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    owner_pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
    return owner_pid.value or None


def window_processes():
    """{pid: area} of every process with a visible top-level window without an owner; area is that of its largest
    such window in pixels. One pass over the windows (windows_of asks for one process)."""
    found = {}

    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):
            owner_pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            area = max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)
            if owner_pid.value and area > found.get(owner_pid.value, -1):
                found[owner_pid.value] = area
        return True

    user32.EnumWindows(_WNDENUMPROC(visit), 0)
    return found


# ---------------------------------------------------------------- console control

_CTRL_HANDLER = ctypes.WINFUNCTYPE(wt.BOOL, wt.DWORD)
kernel32.SetConsoleCtrlHandler.argtypes = [_CTRL_HANDLER, wt.BOOL]
_ctrl_handlers = []


def add_console_close_handler(callback):
    """Call callback(event) when the console window is closed or the user logs
    off or shuts down (events 2, 5, 6). Windows ends the process a few seconds
    after the callback returns. Returns a token for remove_console_close_handler."""
    def handler(event):
        if event in (2, 5, 6):
            try:
                callback(event)
            except Exception:
                pass
            return True
        return False

    wrapped = _CTRL_HANDLER(handler)
    if not kernel32.SetConsoleCtrlHandler(wrapped, True):
        return None
    _ctrl_handlers.append(wrapped)
    return wrapped


def remove_console_close_handler(token):
    if token is not None and token in _ctrl_handlers:
        kernel32.SetConsoleCtrlHandler(token, False)
        _ctrl_handlers.remove(token)


# ---------------------------------------------------------------- power and machine state

def keep_awake(on):
    """Hold (or drop) the request that keeps the system and the display awake.
    A runner may make no such request itself, and a scripted pad is not user activity."""
    flags = 0x80000000 | (0x00000001 | 0x00000002 if on else 0)
    kernel32.SetThreadExecutionState(flags)


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wt.DWORD), ("BatteryFullLifeTime", wt.DWORD)]


def on_battery():
    """True on battery, False on mains, None when Windows does not know."""
    status = _SYSTEM_POWER_STATUS()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return None
    return {0: True, 1: False}.get(status.ACLineStatus)


def power_plan():
    """Name of the active power plan, or None."""
    try:
        powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
        scheme = ctypes.c_void_p()
        powrprof.PowerGetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        if powrprof.PowerGetActiveScheme(None, ctypes.byref(scheme)) != 0:
            return None
        try:
            size = wt.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(512)
            powrprof.PowerReadFriendlyName.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                                       ctypes.c_void_p, ctypes.c_void_p,
                                                       ctypes.POINTER(wt.DWORD)]
            if powrprof.PowerReadFriendlyName(None, scheme, None, None, buffer, ctypes.byref(size)) != 0:
                return None
            return buffer.value or None
        finally:
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree(scheme)
    except (OSError, AttributeError):
        return None


class _DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", wt.WCHAR * 32), ("dmSpecVersion", wt.WORD), ("dmDriverVersion", wt.WORD),
                ("dmSize", wt.WORD), ("dmDriverExtra", wt.WORD), ("dmFields", wt.DWORD),
                ("dmUnion", ctypes.c_byte * 16), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                ("dmCollate", ctypes.c_short), ("dmFormName", wt.WCHAR * 32), ("dmLogPixels", wt.WORD),
                ("dmBitsPerPel", wt.DWORD), ("dmPelsWidth", wt.DWORD), ("dmPelsHeight", wt.DWORD),
                ("dmDisplayFlags", wt.DWORD), ("dmDisplayFrequency", wt.DWORD), ("dmICMMethod", wt.DWORD),
                ("dmICMIntent", wt.DWORD), ("dmMediaType", wt.DWORD), ("dmDitherType", wt.DWORD),
                ("dmReserved1", wt.DWORD), ("dmReserved2", wt.DWORD), ("dmPanningWidth", wt.DWORD),
                ("dmPanningHeight", wt.DWORD)]


def display_mode():
    """Mode of the primary display as "1920x1200@120", or None."""
    mode = _DEVMODEW()
    mode.dmSize = ctypes.sizeof(mode)
    user32.EnumDisplaySettingsW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(_DEVMODEW)]
    if not user32.EnumDisplaySettingsW(None, 0xFFFFFFFF, ctypes.byref(mode)):
        return None
    return "%dx%d@%d" % (mode.dmPelsWidth, mode.dmPelsHeight, mode.dmDisplayFrequency)


def _cpu_times():
    idle, kernel, user = ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64()
    kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    return idle.value, kernel.value + user.value


# ---------------------------------------------------------------- graphics card (DXGI) and its load (PDH)

GPU_VENDORS = {0x10DE: "nvidia", 0x1002: "amd", 0x1022: "amd", 0x8086: "intel", 0x8087: "intel"}
_DXGI_ADAPTER_FLAG_SOFTWARE = 2
_DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE = 2
_MONITOR_DEFAULTTOPRIMARY = 1
_IID_IDXGIFactory1 = "770aae78-f26f-4dba-a829-253c83d1b387"
_IID_IDXGIFactory6 = "c1b6694f-ff09-44a9-b03c-77900a0a1d17"
_IID_IDXGIAdapter1 = "29038f61-3839-4626-91fd-086879011a05"
_IID_IDXGIDevice = "54ec77fa-1377-44e6-8c32-88fd5f44c84c"
_IID_ID3D10Device = "9b7e4c0f-342c-4106-a19f-4f2704f689f0"
# vtable slots (IUnknown 0-2, IDXGIObject 3-6)
_FACTORY1_ENUM_ADAPTERS1 = 12
_FACTORY6_ENUM_ADAPTER_BY_GPU_PREFERENCE = 29
_ADAPTER_ENUM_OUTPUTS = 7
_ADAPTER_CHECK_INTERFACE_SUPPORT = 9
_ADAPTER1_GET_DESC1 = 10
_OUTPUT_GET_DESC = 7
_DISPLAY_CLASS_KEY = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


class _ADAPTER_LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class _DXGI_ADAPTER_DESC1(ctypes.Structure):
    _fields_ = [("Description", wt.WCHAR * 128), ("VendorId", wt.UINT), ("DeviceId", wt.UINT),
                ("SubSysId", wt.UINT), ("Revision", wt.UINT), ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t), ("SharedSystemMemory", ctypes.c_size_t),
                ("AdapterLuid", _ADAPTER_LUID), ("Flags", wt.UINT)]


class _DXGI_OUTPUT_DESC(ctypes.Structure):
    _fields_ = [("DeviceName", wt.WCHAR * 32), ("DesktopCoordinates", wt.RECT), ("AttachedToDesktop", wt.BOOL),
                ("Rotation", wt.UINT), ("Monitor", wt.HANDLE)]


def _com_call(pointer, slot, restype, *argtypes):
    """The method in vtable slot `slot` of a COM object pointer, as a callable taking the remaining arguments."""
    table = ctypes.cast(ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    function = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(table[slot])
    return lambda *args: function(pointer, *args)


def _com_release(pointer):
    if pointer:
        _com_call(pointer, 2, wt.ULONG)()


def _iid(text):
    return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def format_driver_version(raw):
    """The UMD version as Windows shows it ("32.0.15.6094") from the 64-bit value DXGI reports."""
    return "%d.%d.%d.%d" % ((raw >> 48) & 0xFFFF, (raw >> 32) & 0xFFFF, (raw >> 16) & 0xFFFF, raw & 0xFFFF)


def vendor_driver_version(vendor, driver_raw):
    """The driver version in the vendor's own form where one is known: NVIDIA's "560.94" is the last five
    digits of the third and fourth parts of "32.0.15.6094"; Intel's is the last two parts ("101.6083"). Other
    vendors (and anything that does not parse) keep the Windows form."""
    try:
        parts = [int(part) for part in str(driver_raw).split(".")]
    except ValueError:
        return driver_raw
    if len(parts) != 4:
        return driver_raw
    if vendor == "nvidia":
        digits = "%d%04d" % (parts[2] % 10, parts[3])
        return "%s.%s" % (digits[:3], digits[3:])
    if vendor == "intel":
        return "%d.%d" % (parts[2], parts[3])
    return driver_raw


def _adapter_desc(adapter):
    desc = _DXGI_ADAPTER_DESC1()
    if _com_call(adapter, _ADAPTER1_GET_DESC1, ctypes.c_long, ctypes.POINTER(_DXGI_ADAPTER_DESC1))(
            ctypes.byref(desc)) != 0:
        return None
    luid = desc.AdapterLuid
    vendor = GPU_VENDORS.get(desc.VendorId, "other")
    raw = None
    for iid in (_IID_IDXGIDevice, _IID_ID3D10Device):
        version = ctypes.c_int64()
        guid = _iid(iid)
        if _com_call(adapter, _ADAPTER_CHECK_INTERFACE_SUPPORT, ctypes.c_long, ctypes.POINTER(_GUID),
                     ctypes.POINTER(ctypes.c_int64))(ctypes.byref(guid), ctypes.byref(version)) == 0:
            raw = format_driver_version(version.value & 0xFFFFFFFFFFFFFFFF)
            break
    return {"vendor": vendor, "vendor_id": "0x%04X" % desc.VendorId, "device_id": "0x%04X" % desc.DeviceId,
            "name": desc.Description.strip() or None, "driver_raw": raw,
            "driver": vendor_driver_version(vendor, raw) if raw else None,
            "luid": "0x%08X_0x%08X" % (luid.HighPart & 0xFFFFFFFF, luid.LowPart),
            "software": bool(desc.Flags & _DXGI_ADAPTER_FLAG_SOFTWARE),
            "dedicated_memory_mb": desc.DedicatedVideoMemory >> 20}


def _adapter_drives_primary_output(adapter, primary_monitor):
    index = 0
    while True:
        output = ctypes.c_void_p()
        if _com_call(adapter, _ADAPTER_ENUM_OUTPUTS, ctypes.c_long, wt.UINT, ctypes.POINTER(ctypes.c_void_p))(
                index, ctypes.byref(output)) != 0:
            return False
        try:
            desc = _DXGI_OUTPUT_DESC()
            if _com_call(output, _OUTPUT_GET_DESC, ctypes.c_long, ctypes.POINTER(_DXGI_OUTPUT_DESC))(
                    ctypes.byref(desc)) == 0 and desc.Monitor and desc.Monitor == primary_monitor:
                return True
        finally:
            _com_release(output)
        index += 1


def _dxgi_adapters():
    """[(description dict, drives the primary output)] of every DXGI adapter in DXGI's order, and the LUID of the
    adapter Windows ranks first for high performance (None when IDXGIFactory6 is missing)."""
    dxgi = ctypes.WinDLL("dxgi")
    dxgi.CreateDXGIFactory1.argtypes = [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
    dxgi.CreateDXGIFactory1.restype = ctypes.c_long
    user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
    user32.MonitorFromPoint.restype = wt.HANDLE
    primary_monitor = user32.MonitorFromPoint(wt.POINT(0, 0), _MONITOR_DEFAULTTOPRIMARY)
    factory = ctypes.c_void_p()
    iid = _iid(_IID_IDXGIFactory1)
    code = dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory))
    if code != 0:
        raise OSError("CreateDXGIFactory1 returned 0x%08X" % (code & 0xFFFFFFFF))
    found, high_performance = [], None
    try:
        index = 0
        while True:
            adapter = ctypes.c_void_p()
            if _com_call(factory, _FACTORY1_ENUM_ADAPTERS1, ctypes.c_long, wt.UINT, ctypes.POINTER(ctypes.c_void_p))(
                    index, ctypes.byref(adapter)) != 0:
                break
            try:
                desc = _adapter_desc(adapter)
                if desc is not None:
                    found.append((desc, _adapter_drives_primary_output(adapter, primary_monitor)))
            finally:
                _com_release(adapter)
            index += 1
        factory6 = ctypes.c_void_p()
        iid6 = _iid(_IID_IDXGIFactory6)
        if _com_call(factory, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(iid6), ctypes.byref(factory6)) == 0:
            try:
                adapter = ctypes.c_void_p()
                iid_adapter = _iid(_IID_IDXGIAdapter1)
                if _com_call(factory6, _FACTORY6_ENUM_ADAPTER_BY_GPU_PREFERENCE, ctypes.c_long, wt.UINT, wt.UINT,
                             ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
                        0, _DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE, ctypes.byref(iid_adapter),
                        ctypes.byref(adapter)) == 0:
                    try:
                        desc = _adapter_desc(adapter)
                        high_performance = desc["luid"] if desc else None
                    finally:
                        _com_release(adapter)
            finally:
                _com_release(factory6)
    finally:
        _com_release(factory)
    return found, high_performance


def choose_gpu(adapters, high_performance_luid):
    """The adapter the game renders on, from [(description, drives the primary output)]: the adapter Windows
    ranks first for high performance when it is a hardware adapter (on a laptop with two graphics chips the
    panel hangs on the integrated one while games run on the discrete one), else the adapter of the primary
    output, else the first hardware adapter. Returns (description or None, how it was chosen)."""
    hardware = [(desc, primary) for desc, primary in adapters if not desc["software"]]
    for desc, _ in hardware:
        if high_performance_luid and desc["luid"] == high_performance_luid:
            return desc, "high_performance"
    for desc, primary in hardware:
        if primary:
            return desc, "primary_output"
    if hardware:
        return hardware[0][0], "first_hardware"
    return None, "none"


def _registry_driver_version(name):
    """DriverVersion of the display adapter whose DriverDesc is name, from the display class key, or None."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS_KEY) as root:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, index)
                except OSError:
                    return None
                index += 1
                try:
                    with winreg.OpenKey(root, sub) as key:
                        if winreg.QueryValueEx(key, "DriverDesc")[0] == name:
                            return str(winreg.QueryValueEx(key, "DriverVersion")[0])
                except OSError:
                    continue
    except (ImportError, OSError):
        return None


def gpu_info():
    """The graphics card the game renders on, from DXGI (any vendor, no vendor tool):
    {"vendor": "nvidia"|"amd"|"intel"|"other", "vendor_id": "0x10DE", "name", "driver" (the vendor's own form,
    NVIDIA "560.94"), "driver_raw" (Windows' "32.0.15.6094"), "luid" ("0x00000000_0x0000ABCD", the form of the
    PDH instance names), "memory_mb" (the card's own memory), "chosen_by", "display_adapter" (name of the
    adapter of the primary output), "adapters" (every adapter: vendor, name, luid, software)}. Never raises:
    when DXGI cannot be read, vendor is "other", the other values are None and "error" says why."""
    empty = {"vendor": "other", "vendor_id": None, "name": None, "driver": None, "driver_raw": None, "luid": None,
             "memory_mb": None, "chosen_by": "none", "display_adapter": None, "adapters": []}
    try:
        adapters, high_performance = _dxgi_adapters()
    except Exception as error:
        empty["error"] = "DXGI could not be read: %s: %s" % (type(error).__name__, error)
        return empty
    chosen, how = choose_gpu(adapters, high_performance)
    listing = [{"vendor": d["vendor"], "vendor_id": d["vendor_id"], "name": d["name"], "luid": d["luid"],
                "software": d["software"], "primary_output": primary} for d, primary in adapters]
    display_adapter = next((d["name"] for d, primary in adapters if primary), None)
    if chosen is None:
        empty.update(adapters=listing, display_adapter=display_adapter, error="DXGI lists no hardware adapter")
        return empty
    info = {key: chosen[key] for key in ("vendor", "vendor_id", "name", "driver", "driver_raw", "luid")}
    if info["driver_raw"] is None and info["name"]:
        info["driver_raw"] = _registry_driver_version(info["name"])
        info["driver"] = vendor_driver_version(info["vendor"], info["driver_raw"]) if info["driver_raw"] else None
    info.update(memory_mb=chosen.get("dedicated_memory_mb"), chosen_by=how, display_adapter=display_adapter,
                adapters=listing)
    return info


_PDH_FMT_DOUBLE = 0x00000200
_PDH_FMT_NOCAP100 = 0x00008000
_PDH_MORE_DATA = 0x800007D2
_PDH_CSTATUS_VALID_DATA = 0
_PDH_CSTATUS_NEW_DATA = 1
GPU_ENGINE_COUNTER = r"\GPU Engine(*)\Utilization Percentage"


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", wt.DWORD), ("doubleValue", ctypes.c_double)]


class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
    _fields_ = [("szName", wt.LPWSTR), ("FmtValue", _PDH_FMT_COUNTERVALUE)]


def _pdh():
    api = ctypes.WinDLL("pdh", use_last_error=True)
    api.PdhOpenQueryW.argtypes = [wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
    api.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.c_size_t,
                                          ctypes.POINTER(ctypes.c_void_p)]
    api.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
    api.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                                 ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    api.PdhCloseQuery.argtypes = [ctypes.c_void_p]
    for name in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterArrayW",
                 "PdhCloseQuery"):
        getattr(api, name).restype = wt.DWORD
    return api


def engine_utilization(samples, luid=None):
    """The graphics card's load from the per-process, per-engine samples of "GPU Engine(*)\\Utilization
    Percentage" ([(instance name, percent)]), as Task Manager shows it: each engine's load is the sum over
    its processes, the card's load is its busiest engine (capped at 100). Only instances of luid when given.
    None when no sample fits."""
    engines = {}
    for name, value in samples:
        parts = name.split("_")
        try:
            at = parts.index("luid")
            instance_luid = "_".join(parts[at + 1:at + 3]).upper().replace("0X", "0x")
            engine = name[name.index("_luid_"):].split("_engtype_")[0]
        except (ValueError, IndexError):
            continue
        if luid and instance_luid.lower() != luid.lower():
            continue
        engines[engine] = engines.get(engine, 0.0) + max(0.0, float(value))
    if not engines:
        return None
    return round(min(100.0, max(engines.values())), 1)


class GpuSampler:
    """The graphics card's load over a time span from PDH: begin(), wait, end() -> percent or None. Works for
    every vendor; needs no rights. Never raises."""

    counter_path = None             # GPU_ENGINE_COUNTER unless a subclass names another

    def __init__(self, luid=None):
        self.luid = luid
        self._api = self._query = self._counter = None
        self.error = None

    def begin(self):
        try:
            self._api = _pdh()
            query, counter = ctypes.c_void_p(), ctypes.c_void_p()
            code = self._api.PdhOpenQueryW(None, 0, ctypes.byref(query))
            if code != 0:
                raise OSError("PdhOpenQueryW returned 0x%08X" % code)
            self._query = query
            code = self._api.PdhAddEnglishCounterW(query, self.counter_path or GPU_ENGINE_COUNTER, 0,
                                                   ctypes.byref(counter))
            if code != 0:
                raise OSError("PdhAddEnglishCounterW returned 0x%08X" % code)
            self._counter = counter
            self._api.PdhCollectQueryData(query)
        except Exception as error:
            self.error = "%s: %s" % (type(error).__name__, error)
            self.close()
        return self

    def end(self):
        if self._counter is None:
            return None
        try:
            code = self._api.PdhCollectQueryData(self._query)
            if code != 0:
                raise OSError("PdhCollectQueryData returned 0x%08X" % code)
            return engine_utilization(self._read(), self.luid)
        except Exception as error:
            self.error = "%s: %s" % (type(error).__name__, error)
            return None
        finally:
            self.close()

    def _read(self):
        for _ in range(4):
            size, count = wt.DWORD(0), wt.DWORD(0)
            code = self._api.PdhGetFormattedCounterArrayW(self._counter, _PDH_FMT_DOUBLE | _PDH_FMT_NOCAP100,
                                                         ctypes.byref(size), ctypes.byref(count), None)
            if code != _PDH_MORE_DATA:
                return []
            buffer = (ctypes.c_byte * (size.value + 4096))()
            size = wt.DWORD(len(buffer))
            code = self._api.PdhGetFormattedCounterArrayW(self._counter, _PDH_FMT_DOUBLE | _PDH_FMT_NOCAP100,
                                                         ctypes.byref(size), ctypes.byref(count), buffer)
            if code == _PDH_MORE_DATA:
                continue
            if code != 0:
                raise OSError("PdhGetFormattedCounterArrayW returned 0x%08X" % code)
            items = ctypes.cast(buffer, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
            return [(items[i].szName, items[i].FmtValue.doubleValue) for i in range(count.value)
                    if items[i].szName and items[i].FmtValue.CStatus in (_PDH_CSTATUS_VALID_DATA,
                                                                           _PDH_CSTATUS_NEW_DATA)]
        return []

    def close(self):
        if self._query is not None and self._api is not None:
            try:
                self._api.PdhCloseQuery(self._query)
            except Exception:
                pass
        self._query = self._counter = None


def process_gpu_memory(samples, pid):
    """The dedicated video memory of one process in bytes from the samples of "GPU Process Memory(*)\\Dedicated
    Usage" ([(instance name, bytes)]; an instance is named pid_<pid>_luid_..._phys_<n>): the sum over the graphics
    cards, as Task Manager's "Dedicated GPU memory" column shows it. None when the process has no instance."""
    prefix = "pid_%d_" % int(pid)
    values = [float(value) for name, value in samples if str(name).lower().startswith(prefix)]
    return int(sum(values)) if values else None


def card_gpu_memory(samples, luid):
    """The dedicated video memory in use on one graphics card in bytes, all programs together, from the samples of
    "GPU Adapter Memory(*)\\Dedicated Usage" (an instance is named luid_<luid>_phys_<n>). None when the card has no
    instance or is not known."""
    prefix = "luid_%s_" % str(luid).lower()
    values = [float(value) for name, value in samples if str(name).lower().startswith(prefix)]
    return int(sum(values)) if luid and values else None


class GpuMemorySampler(GpuSampler):
    """The dedicated video memory of a process from PDH, read as often as asked: begin(), read(pid) -> bytes or
    None, close(). Works for every vendor; needs no rights. Never raises."""

    counter_path = "\\GPU Process Memory(*)\\Dedicated Usage"

    def read(self, pid):
        if self._counter is None:
            return None
        try:
            code = self._api.PdhCollectQueryData(self._query)
            if code != 0:
                raise OSError("PdhCollectQueryData returned 0x%08X" % code)
            return process_gpu_memory(self._read(), pid)
        except Exception as error:
            self.error = "%s: %s" % (type(error).__name__, error)
            return None


class CardMemorySampler(GpuSampler):
    """The same for a whole graphics card (its luid): begin(), read() -> bytes or None, close()."""

    counter_path = "\\GPU Adapter Memory(*)\\Dedicated Usage"

    def read(self):
        if self._counter is None:
            return None
        try:
            code = self._api.PdhCollectQueryData(self._query)
            if code != 0:
                raise OSError("PdhCollectQueryData returned 0x%08X" % code)
            return card_gpu_memory(self._read(), self.luid)
        except Exception as error:
            self.error = "%s: %s" % (type(error).__name__, error)
            return None


def gpu_utilization(sample_s=1.0, luid=None):
    """The graphics card's load in percent over sample_s seconds (PDH "GPU Engine", any vendor), for the
    adapter with that LUID (gpu_info()["luid"]) or all adapters; None when it cannot be read."""
    sampler = GpuSampler(luid).begin()
    time.sleep(max(0.05, sample_s))
    return sampler.end()


QUIET_CPU_PERCENT = 15.0
QUIET_GPU_PERCENT = 20.0


def machine_state(sample_s=2.0):
    """What the PC looks like right before a run: graphics card (DXGI) and driver, display mode, power, and
    whether it is quiet. Load is measured over sample_s seconds: total CPU load over all cores, and the
    graphics card's load (PDH, its busiest engine)."""
    gpu = gpu_info()
    sampler = GpuSampler(gpu.get("luid")).begin()
    idle_0, total_0 = _cpu_times()
    time.sleep(max(0.0, sample_s))
    idle_1, total_1 = _cpu_times()
    gpu_load = sampler.end()
    cpu = None
    if total_1 > total_0:
        cpu = round(100.0 * (1.0 - (idle_1 - idle_0) / (total_1 - total_0)), 1)
    quiet = None
    if cpu is not None:
        quiet = cpu <= QUIET_CPU_PERCENT and (gpu_load is None or gpu_load <= QUIET_GPU_PERCENT)
    return {
        "gpu": gpu.get("name"),
        "gpu_vendor": gpu.get("vendor"),
        "gpu_vendor_id": gpu.get("vendor_id"),
        "driver": gpu.get("driver"),
        "driver_raw": gpu.get("driver_raw"),
        "gpu_source": "dxgi",
        "display": display_mode(),
        "on_battery": on_battery(),
        "power_plan": power_plan(),
        "quiet": quiet,
        "cpu_load_percent": cpu,
        "gpu_utilization_percent": gpu_load,
        "sample_s": sample_s,
    }


# ---------------------------------------------------------------- display state

_PBT_POWERSETTINGCHANGE = 0x8013
_DEVICE_NOTIFY_CALLBACK = 2
# Power settings whose current value Windows sends right after a registration; their meanings are in display.py.
POWER_SETTINGS = (("console_display", "6fe69556-704a-47a0-8f24-c28d936fda47"),    # GUID_CONSOLE_DISPLAY_STATE
                  ("lid", "ba3e0f4d-b817-4094-a2d1-d56379e6a0f3"),                # GUID_LIDSWITCH_STATE_CHANGE
                  ("monitor_power", "02731015-4510-4526-99e6-e5a17ebd1aea"))      # GUID_MONITOR_POWER_ON
DISPLAY_WAIT_S = 1.0


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text):
    value = _GUID()
    ctypes.memmove(ctypes.byref(value), uuid.UUID(text).bytes_le, 16)
    return value


class _POWERBROADCAST_SETTING(ctypes.Structure):
    _fields_ = [("PowerSetting", _GUID), ("DataLength", wt.DWORD), ("Data", ctypes.c_ubyte * 1)]


_DEVICE_NOTIFY_CALLBACK_ROUTINE = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p, wt.ULONG, ctypes.c_void_p)


class _DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS(ctypes.Structure):
    _fields_ = [("Callback", _DEVICE_NOTIFY_CALLBACK_ROUTINE), ("Context", ctypes.c_void_p)]


class _PowerRead:
    """The values of one display_state() call, filled in by the callback on Windows' own thread."""

    def __init__(self):
        self.condition = threading.Condition()
        self.values = {}
        self.expected = set()

    def put(self, name, value):
        with self.condition:
            self.values[name] = value
            self.condition.notify_all()

    def expect(self, name):
        with self.condition:
            self.expected.add(name)

    def wait(self, timeout_s):
        with self.condition:
            self.condition.wait_for(lambda: self.expected <= set(self.values), max(0.0, timeout_s))
            return dict(self.values)


_power_lock = threading.Lock()
_power_listeners = {}               # context number -> (_PowerRead, setting name, GUID bytes)
_power_contexts = itertools.count(1)


def _on_power_setting(context, kind, setting):
    """DEVICE_NOTIFY_CALLBACK_ROUTINE. Windows calls it on a thread of its own: it must never raise."""
    try:
        if kind != _PBT_POWERSETTINGCHANGE or not setting or not context:
            return 0
        with _power_lock:
            listener = _power_listeners.get(context)
        if listener is None:
            return 0
        reader, name, guid = listener
        head = _POWERBROADCAST_SETTING.from_address(setting)
        if bytes(head.PowerSetting) != guid or not 1 <= head.DataLength <= 64:
            return 0
        data = ctypes.string_at(setting + _POWERBROADCAST_SETTING.Data.offset, head.DataLength)
        reader.put(name, int.from_bytes(data[:4], "little"))
    except Exception:
        pass
    return 0


# One callback for the life of the process: Windows may still be inside it when an unregistration returns, so
# it is never freed.
_power_callback = _DEVICE_NOTIFY_CALLBACK_ROUTINE(_on_power_setting)


def _powrprof():
    api = ctypes.WinDLL("powrprof", use_last_error=True)
    api.PowerSettingRegisterNotification.argtypes = [ctypes.POINTER(_GUID), wt.DWORD,
                                                     ctypes.POINTER(_DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS),
                                                     ctypes.POINTER(ctypes.c_void_p)]
    api.PowerSettingRegisterNotification.restype = wt.DWORD
    api.PowerSettingUnregisterNotification.argtypes = [ctypes.c_void_p]
    api.PowerSettingUnregisterNotification.restype = wt.DWORD
    return api


def _power_settings(wait_s=DISPLAY_WAIT_S):
    """({name: value} of the POWER_SETTINGS Windows reported within wait_s, {name: why not} for the others).
    Every registration made here is undone before it returns."""
    names = [name for name, _ in POWER_SETTINGS]
    try:
        api = _powrprof()
    except (OSError, AttributeError) as error:
        return {}, dict.fromkeys(names, "the power notifications are not available: %s" % error)
    reader = _PowerRead()
    reasons = {}
    registered = []
    try:
        for name, text in POWER_SETTINGS:
            context = next(_power_contexts)
            guid = _guid(text)
            params = _DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS(_power_callback, ctypes.c_void_p(context))
            handle = ctypes.c_void_p()
            with _power_lock:
                _power_listeners[context] = (reader, name, bytes(guid))
            try:
                code = api.PowerSettingRegisterNotification(ctypes.byref(guid), _DEVICE_NOTIFY_CALLBACK,
                                                            ctypes.byref(params), ctypes.byref(handle))
            except Exception as error:
                code = None
                reasons[name] = "PowerSettingRegisterNotification failed: %s: %s" % (type(error).__name__, error)
            if code == 0 and handle.value:
                registered.append((context, handle, guid, params))
                reader.expect(name)
                continue
            with _power_lock:
                _power_listeners.pop(context, None)
            reasons.setdefault(name, "PowerSettingRegisterNotification returned %s" % (
                "error %d" % code if code else "no handle"))
        if registered:
            reader.wait(wait_s)
    finally:
        for context, handle, _, _ in registered:
            try:
                api.PowerSettingUnregisterNotification(handle)
            except Exception:
                pass
            with _power_lock:
                _power_listeners.pop(context, None)
    values = reader.wait(0.0)
    for name in names:
        if name not in values and name not in reasons:
            reasons[name] = "Windows sent no value within %.1f s" % wait_s
            if name == "lid":
                reasons[name] += " (a desktop has no lid switch and sends none)"
    return values, reasons


_QDC_ONLY_ACTIVE_PATHS = 0x00000002
_ERROR_INSUFFICIENT_BUFFER = 122
_DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE = 1
_DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2
_OUTPUT_TECHNOLOGIES = {
    0xFFFFFFFF: "other", 0: "hd15", 1: "svideo", 2: "composite_video", 3: "component_video", 4: "dvi", 5: "hdmi",
    6: "lvds", 8: "d_jpn", 9: "sdi", 10: "displayport_external", 11: "displayport_embedded", 12: "udi_external",
    13: "udi_embedded", 14: "sdtv_dongle", 15: "miracast", 16: "indirect_wired", 17: "indirect_virtual",
    18: "displayport_usb_tunnel", 0x80000000: "internal",
}


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class _RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", ctypes.c_uint32), ("Denominator", ctypes.c_uint32)]


class _PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [("adapterId", _LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                ("statusFlags", ctypes.c_uint32)]


class _PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [("adapterId", _LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                ("outputTechnology", ctypes.c_uint32), ("rotation", ctypes.c_uint32), ("scaling", ctypes.c_uint32),
                ("refreshRate", _RATIONAL), ("scanLineOrdering", ctypes.c_uint32), ("targetAvailable", wt.BOOL),
                ("statusFlags", ctypes.c_uint32)]


class _PATH_INFO(ctypes.Structure):
    _fields_ = [("sourceInfo", _PATH_SOURCE_INFO), ("targetInfo", _PATH_TARGET_INFO), ("flags", ctypes.c_uint32)]


class _REGION(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_uint32), ("cy", ctypes.c_uint32)]


class _VIDEO_SIGNAL_INFO(ctypes.Structure):
    _fields_ = [("pixelRate", ctypes.c_uint64), ("hSyncFreq", _RATIONAL), ("vSyncFreq", _RATIONAL),
                ("activeSize", _REGION), ("totalSize", _REGION), ("videoStandard", ctypes.c_uint32),
                ("scanLineOrdering", ctypes.c_uint32)]


class _SOURCE_MODE(ctypes.Structure):
    _fields_ = [("width", ctypes.c_uint32), ("height", ctypes.c_uint32), ("pixelFormat", ctypes.c_uint32),
                ("position", wt.POINT)]


class _MODE_UNION(ctypes.Union):
    _fields_ = [("targetMode", _VIDEO_SIGNAL_INFO), ("sourceMode", _SOURCE_MODE),
                ("desktopImageInfo", ctypes.c_byte * 40)]


class _MODE_INFO(ctypes.Structure):
    _fields_ = [("infoType", ctypes.c_uint32), ("id", ctypes.c_uint32), ("adapterId", _LUID), ("mode", _MODE_UNION)]


class _DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("adapterId", _LUID), ("id", ctypes.c_uint32)]


class _TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", _DEVICE_INFO_HEADER), ("flags", ctypes.c_uint32), ("outputTechnology", ctypes.c_uint32),
                ("edidManufactureId", ctypes.c_uint16), ("edidProductCodeId", ctypes.c_uint16),
                ("connectorInstance", ctypes.c_uint32), ("monitorFriendlyDeviceName", wt.WCHAR * 64),
                ("monitorDevicePath", wt.WCHAR * 128)]


def _displayconfig():
    user32.GetDisplayConfigBufferSizes.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                                                   ctypes.POINTER(ctypes.c_uint32)]
    user32.GetDisplayConfigBufferSizes.restype = wt.LONG
    user32.QueryDisplayConfig.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(_PATH_INFO),
                                          ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(_MODE_INFO), ctypes.c_void_p]
    user32.QueryDisplayConfig.restype = wt.LONG
    user32.DisplayConfigGetDeviceInfo.argtypes = [ctypes.POINTER(_DEVICE_INFO_HEADER)]
    user32.DisplayConfigGetDeviceInfo.restype = wt.LONG
    return user32


def _active_displays():
    """(the active display paths as display.py describes them, or None; why None)."""
    api = _displayconfig()
    for _ in range(3):
        path_count, mode_count = ctypes.c_uint32(), ctypes.c_uint32()
        code = api.GetDisplayConfigBufferSizes(_QDC_ONLY_ACTIVE_PATHS, ctypes.byref(path_count),
                                               ctypes.byref(mode_count))
        if code != 0:
            return None, "GetDisplayConfigBufferSizes returned error %d" % code
        paths = (_PATH_INFO * max(1, path_count.value))()
        modes = (_MODE_INFO * max(1, mode_count.value))()
        code = api.QueryDisplayConfig(_QDC_ONLY_ACTIVE_PATHS, ctypes.byref(path_count), paths,
                                      ctypes.byref(mode_count), modes, None)
        if code != _ERROR_INSUFFICIENT_BUFFER:
            break
    if code != 0:
        return None, "QueryDisplayConfig returned error %d" % code
    found = []
    for path in paths[:path_count.value]:
        target = path.targetInfo
        technology, name = target.outputTechnology, None
        info = _TARGET_DEVICE_NAME()
        info.header.type = _DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME
        info.header.size = ctypes.sizeof(info)
        info.header.adapterId = target.adapterId
        info.header.id = target.id
        if api.DisplayConfigGetDeviceInfo(ctypes.byref(info.header)) == 0:
            technology, name = info.outputTechnology, info.monitorFriendlyDeviceName or None
        technology = _OUTPUT_TECHNOLOGIES.get(technology, "unknown_%d" % technology)
        monitor = {"technology": technology, "internal": display.is_internal(technology), "name": name,
                   "width": None, "height": None, "refresh_hz": None}
        index = path.sourceInfo.modeInfoIdx
        if index < mode_count.value and modes[index].infoType == _DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE:
            monitor["width"] = modes[index].mode.sourceMode.width
            monitor["height"] = modes[index].mode.sourceMode.height
        if target.refreshRate.Denominator:
            monitor["refresh_hz"] = round(target.refreshRate.Numerator / target.refreshRate.Denominator, 2)
        found.append(monitor)
    return found, None


def display_state(wait_s=DISPLAY_WAIT_S):
    """Whether the game's frames can be seen on a screen right now: the lid, the console display, the active
    display paths, and the judgement of display.judge() (shape in display.py). Read-only; waits at most about
    wait_s for Windows' answers; never raises: what cannot be read is None, with the reason in "reasons"."""
    reasons = {}
    try:
        values, power_reasons = _power_settings(wait_s)
    except Exception as error:
        values = {}
        power_reasons = dict.fromkeys((name for name, _ in POWER_SETTINGS),
                                      "the power notifications failed: %s: %s" % (type(error).__name__, error))
    reasons.update(power_reasons)
    try:
        monitors, problem = _active_displays()
    except Exception as error:
        monitors, problem = None, "the display configuration cannot be read: %s: %s" % (type(error).__name__, error)
    if problem:
        reasons["monitors"] = problem
    try:
        moment = utc_iso()
    except Exception:
        moment = None
    try:
        return display.make_state(values.get("lid"), values.get("console_display"), values.get("monitor_power"),
                                  monitors, reasons, source="windows", utc=moment)
    except Exception as error:
        return {"lid": None, "console_display": None, "monitor_power": None, "monitors": None, "shown": None,
                "shown_reason": "the display state could not be judged: %s: %s" % (type(error).__name__, error),
                "reasons": reasons, "source": "windows", "utc": moment}
