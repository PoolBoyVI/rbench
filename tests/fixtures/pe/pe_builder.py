# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Synthetic PE images for the runner detection tests (WP-E2). Nothing here is taken from a real program: the
images are built field by field in memory, with made-up strings, and are never started.

    build_pe(exports={"D3D12SDKVersion": 620}, imports=["xinput1_4.dll"], strings=[b"LARP_DATA_DIR", ...])
    runner_pe("LARP", build_id=b"ALDER-BUILD-ID:dev;")       -> the bytes of a constructed runner of the family

The layout is a valid PE32+ (or PE32) header, a .text section with one `ret`, and a .rdata section holding the
export directory, the import and delay-import directories, D3D12SDKVersion (a DWORD), D3D12SDKPath (a pointer to
".\\D3D12\\") and the extra strings. Standard library only.
"""
import os
import struct

IMAGE_BASE = 0x140000000
SECTION_ALIGN = 0x1000
FILE_ALIGN = 0x200
HARNESS_SUFFIXES = ("DATA_DIR", "CACHE_DIR", "SHADER_REPLACE", "DLSS_PATH", "STREAMLINE_DIR", "INPUT_SCRIPT")


def _align(value, alignment):
    return (value + alignment - 1) // alignment * alignment


class _Blob:
    """A section body that hands out RVAs as data is appended."""

    def __init__(self, rva):
        self.rva = rva
        self.data = bytearray()

    def add(self, payload, align=8):
        while len(self.data) % align:
            self.data.append(0)
        at = self.rva + len(self.data)
        self.data += payload
        return at

    def patch(self, rva, payload):
        offset = rva - self.rva
        self.data[offset:offset + len(payload)] = payload


def build_pe(exports=None, imports=(), delay_imports=(), strings=(), machine=0x8664, pe32_plus=True, dll=False,
             subsystem=3, sdk_path=".\\D3D12\\", truncate=None):
    """The bytes of a constructed PE image.

    exports: {name: int value (a DWORD) | None}; "D3D12SDKPath" is exported as a pointer to sdk_path.
    imports / delay_imports: DLL names. strings: extra bytes put into .rdata as they are (no separators, as Rust
    lays out its literals). truncate: cut the file to that many bytes (a damaged image)."""
    exports = dict(exports or {})
    text_rva = SECTION_ALIGN
    rdata_rva = 2 * SECTION_ALIGN
    rdata = _Blob(rdata_rva)

    # Exported data.
    export_rvas = {}
    for name in sorted(exports):
        if name == "D3D12SDKPath":
            continue
        value = exports[name]
        export_rvas[name] = rdata.add(struct.pack("<I", value or 0), 4)
    if "D3D12SDKPath" in exports:
        text_at = rdata.add(sdk_path.encode("latin-1") + b"\0", 1)
        export_rvas["D3D12SDKPath"] = rdata.add(
            struct.pack("<Q" if pe32_plus else "<I", IMAGE_BASE + text_at if pe32_plus else 0x400000 + text_at), 8)

    # Export directory.
    export_dir = (0, 0)
    if export_rvas:
        names = sorted(export_rvas)
        module_name = rdata.add(b"constructed.exe\0", 1)
        name_rvas = [rdata.add(name.encode("ascii") + b"\0", 1) for name in names]
        functions = rdata.add(b"".join(struct.pack("<I", export_rvas[name]) for name in names), 4)
        name_table = rdata.add(b"".join(struct.pack("<I", rva) for rva in name_rvas), 4)
        ordinals = rdata.add(b"".join(struct.pack("<H", index) for index in range(len(names))), 2)
        directory = struct.pack("<IIHHIIIIIII", 0, 0, 0, 0, module_name, 1, len(names), len(names), functions,
                                name_table, ordinals)
        export_dir = (rdata.add(directory, 4), len(directory))

    # Import directory: one function per DLL, a lookup table and an address table.
    thunk = "<Q" if pe32_plus else "<I"
    import_dir = (0, 0)
    if imports:
        descriptors = []
        for dll_name in imports:
            name_rva = rdata.add(dll_name.encode("ascii") + b"\0", 1)
            hint = rdata.add(struct.pack("<H", 0) + b"ConstructedEntry\0", 2)
            lookup = rdata.add(struct.pack(thunk, hint) + struct.pack(thunk, 0), 8)
            address = rdata.add(struct.pack(thunk, hint) + struct.pack(thunk, 0), 8)
            descriptors.append(struct.pack("<IIIII", lookup, 0, 0, name_rva, address))
        table = b"".join(descriptors) + b"\0" * 20
        import_dir = (rdata.add(table, 4), len(table))

    delay_dir = (0, 0)
    if delay_imports:
        descriptors = []
        for dll_name in delay_imports:
            name_rva = rdata.add(dll_name.encode("ascii") + b"\0", 1)
            handle = rdata.add(b"\0" * 8, 8)
            address = rdata.add(b"\0" * 16, 8)
            names = rdata.add(b"\0" * 16, 8)
            descriptors.append(struct.pack("<IIIIIIII", 1, name_rva, handle, address, names, 0, 0, 0))
        table = b"".join(descriptors) + b"\0" * 32
        delay_dir = (rdata.add(table, 4), len(table))

    for text in strings:
        rdata.add(bytes(text), 1)

    text_body = b"\xc3"
    headers_size = _align(0x80 + 4 + 20 + (240 if pe32_plus else 224) + 2 * 40, FILE_ALIGN)
    text_raw = _align(len(text_body), FILE_ALIGN)
    rdata_raw = _align(len(rdata.data), FILE_ALIGN)
    image_size = rdata_rva + _align(len(rdata.data) or 1, SECTION_ALIGN)

    dos = bytearray(0x80)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x80)
    characteristics = 0x0022 | (0x2000 if dll else 0)
    optional_size = 240 if pe32_plus else 224
    coff = struct.pack("<HHIIIHH", machine, 2, 0, 0, 0, optional_size, characteristics)
    directories = [(0, 0)] * 16
    directories[0] = export_dir
    directories[1] = import_dir
    directories[13] = delay_dir
    if pe32_plus:
        optional = struct.pack("<HBBIIIII", 0x20B, 14, 0, text_raw, rdata_raw, 0, text_rva, text_rva)
        optional += struct.pack("<QIIHHHHHHIIII", IMAGE_BASE, SECTION_ALIGN, FILE_ALIGN, 6, 0, 0, 0, 6, 0, 0,
                                image_size, headers_size, 0)
        optional += struct.pack("<HHQQQQII", subsystem, 0x8160, 0x100000, 0x1000, 0x100000, 0x1000, 0, 16)
    else:
        optional = struct.pack("<HBBIIIIII", 0x10B, 14, 0, text_raw, rdata_raw, 0, text_rva, text_rva, rdata_rva)
        optional += struct.pack("<IIIHHHHHHIIII", 0x400000, SECTION_ALIGN, FILE_ALIGN, 6, 0, 0, 0, 6, 0, 0,
                                image_size, headers_size, 0)
        optional += struct.pack("<HHIIIIII", subsystem, 0x8140, 0x100000, 0x1000, 0x100000, 0x1000, 0, 16)
    optional += b"".join(struct.pack("<II", rva, size) for rva, size in directories)
    assert len(optional) == optional_size, len(optional)

    def section(name, rva, virtual, raw_pointer, raw_size, flags):
        return struct.pack("<8sIIIIIIHHI", name, virtual, rva, raw_size, raw_pointer, 0, 0, 0, 0, flags)

    text_pointer = headers_size
    rdata_pointer = text_pointer + text_raw
    table = section(b".text", text_rva, len(text_body), text_pointer, text_raw, 0x60000020)
    table += section(b".rdata", rdata_rva, max(len(rdata.data), 1), rdata_pointer, rdata_raw, 0xC0000040)
    headers = bytes(dos) + b"PE\0\0" + coff + optional + table
    image = bytearray(headers.ljust(headers_size, b"\0"))
    image += text_body.ljust(text_raw, b"\0")
    image += bytes(rdata.data).ljust(rdata_raw, b"\0")
    if truncate is not None:
        image = image[:truncate]
    return bytes(image)


def harness_strings(prefix, suffixes=HARNESS_SUFFIXES):
    """The environment-variable names a runner of this prefix reads, run together like Rust literals."""
    return [b"".join((prefix + "_" + suffix).encode("ascii") + b"constructed" for suffix in suffixes)]


def runner_pe(prefix, build_id=None, extra=(), sdk_version=620, xinput=True, delay_xinput=False, dll=False,
              machine=0x8664, pe32_plus=True, subsystem=3, suffixes=HARNESS_SUFFIXES, vc=True, sdk_path=True):
    """A constructed runner of the family: the export, the static import, the prefix's variables, --execute,
    series-x and, when given, a build id (bytes such as b"LIMITALDER-BUILD-ID:dev;")."""
    exports = {}
    if sdk_version is not None:
        exports["D3D12SDKVersion"] = sdk_version
        if sdk_path:
            exports["D3D12SDKPath"] = None
    imports = ["kernel32.dll", "d3d12.dll"]
    if xinput:
        imports.append("xinput1_4.dll")
    if vc:
        imports += ["msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"]
    strings = list(harness_strings(prefix, suffixes)) if prefix else []
    strings += [b"--execute", b"--console", b"series-x", b"series-s"]
    if build_id:
        strings.append(build_id)
    strings += list(extra)
    return build_pe(exports=exports, imports=imports, delay_imports=["xinput1_4.dll"] if delay_xinput else (),
                    strings=strings, machine=machine, pe32_plus=pe32_plus, dll=dll, subsystem=subsystem)


def version_text(key, text):
    """One entry of a version resource, such as FileDescription, as a resource compiler writes it."""
    name, value = ((part + "\0").encode("utf-16-le") for part in (key, text))
    head = 6 + len(name) + (-(6 + len(name)) % 4)
    return struct.pack("<HHH", head + len(value), len(value) // 2, 1) + name.ljust(head - 6, b"\0") + value


def launcher_pe(says="", extra=(), **options):
    """A constructed launcher: a program with a window that says this of itself in its version resource."""
    return build_pe(imports=["kernel32.dll", "user32.dll"], strings=[version_text("CompanyName", "Constructed"),
                    version_text("FileDescription", says)] + list(extra), **dict({"subsystem": 2}, **options))


def d3d12_core_pe(sdk_version=620):
    """A constructed D3D12Core.dll: a DLL that exports D3D12SDKVersion."""
    return build_pe(exports={"D3D12SDKVersion": sdk_version}, imports=["kernel32.dll"], dll=True, subsystem=3)


# ---------------------------------------------------------------- folders of constructed runners

def write_file(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


NEEDS_SHADERS = b"no replacement shaders: none of these folders exists: "


def write_runner_folder(folder, exe_name="alder.exe", prefix="LARP", build_id=b"LIMITALDER-BUILD-ID:dev;",
                        shader="beside", d3d12=None, extra=(), stray=False, dlls=True, licence=True,
                        needs_shaders=True, **pe_options):
    """A constructed runner folder like a release or a cargo output: the program, shader-replace (beside it,
    "up" two folders above, or None), D3D12\\D3D12Core.dll of version d3d12 (None: no folder), SDL3.dll and a VC
    runtime DLL, a licence, and with stray the items a pick must not copy. needs_shaders: the program says that it
    does not start without shader-replace (an older one). Returns the program's path."""
    if needs_shaders:
        extra = tuple(extra) + (NEEDS_SHADERS,)
    exe = write_file(os.path.join(folder, exe_name), runner_pe(prefix, build_id, extra=extra, **pe_options))
    if shader == "beside":
        base = folder
    elif shader == "up":
        base = os.path.dirname(os.path.dirname(folder))
    else:
        base = None
    if base is not None:
        write_file(os.path.join(base, "shader-replace", "constructed-a.bin"), b"constructed shader A" * 10)
        write_file(os.path.join(base, "shader-replace", "nvidia-od", "constructed-b.bin"), b"constructed shader B")
    if d3d12 is not None:
        write_file(os.path.join(folder, "D3D12", "D3D12Core.dll"), d3d12_core_pe(d3d12))
    if dlls:
        write_file(os.path.join(folder, "SDL3.dll"), b"MZ constructed SDL3 stand-in")
        write_file(os.path.join(folder, "vcruntime140.dll"), b"MZ constructed VC runtime stand-in")
    if licence:
        write_file(os.path.join(folder, "LICENSE"), b"constructed licence text")
    if stray:
        write_file(os.path.join(folder, "birch.env"), b"CONSTRUCTED=1")
        write_file(os.path.join(folder, "xinput1_4.dll"), b"MZ constructed proxy stand-in")
        write_file(os.path.join(folder, "mods", "constructed.mod"), b"constructed mod")
        write_file(os.path.join(folder, "cache", "constructed.bin"), b"constructed cache")
        write_file(os.path.join(folder, "launcher.ps1"), b"# constructed script")
    return exe


def install_d3d12_runtime(library_dir, version="1.620.2", sdk=None):
    """A constructed shared D3D12 runtime where rbench.runtimes looks for it (<library>\\runtimes\\d3d12\\<v>)."""
    folder = os.path.join(library_dir, "runtimes", "d3d12", version)
    sdk = sdk if sdk is not None else int(version.split(".")[1])
    write_file(os.path.join(folder, "D3D12Core.dll"), d3d12_core_pe(sdk))
    write_file(os.path.join(folder, "LICENSE.txt"), b"constructed licence")
    write_file(os.path.join(folder, "LICENSE-CODE.txt"), b"constructed code licence")
    return folder
