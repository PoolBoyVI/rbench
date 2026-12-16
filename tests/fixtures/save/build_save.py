# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Build the constructed data folder in tests/fixtures/save/data (python -I build_save.py).

Every byte is made up here: invented container ids, invented titles and times, a payload of filler text, and a
settings profile whose JSON holds only the keys rbench reads. It has the game's container layout (ASAV data blob,
header blob with a UTF-16 title, manifest of blob names) so that rbench.save can be tested without a game. The
user folder below saves is the runner-fixed one every runner uses.

test_save.py checks that the committed folder equals what build() writes.
"""
import json
import os
import struct
import sys

TITLE_ID = "7952987A"
USER = os.path.join("0009000000000001", "00000000-0000-0000-0000-00007952987a")
PAYLOAD_AT = 0x170
KINDS = {"SARC": 1, "SettingsProfileSettings": 2, "Player": 3}


def joaat(text):
    mask = 0xFFFFFFFF
    value = 0
    for byte in text.encode("utf-8"):
        value = (value + byte) & mask
        value = (value + (value << 10)) & mask
        value ^= value >> 6
    value = (value + (value << 3)) & mask
    value ^= value >> 11
    value = (value + (value << 15)) & mask
    return value


def key(name):
    return "$0x%08x" % joaat(name)


def data_blob(prefix, title, seconds, payload):
    kind = KINDS["SARC" if prefix.startswith("SARC") else prefix]
    head = bytearray(PAYLOAD_AT)
    head[0:4] = b"ASAV"
    struct.pack_into("<IIII", head, 4, 2, kind, 0, 0)
    struct.pack_into("<I", head, 0x14, PAYLOAD_AT)
    struct.pack_into("<I", head, 0x20, seconds)
    name = title.encode("utf-16-le")[:250]
    head[40:40 + len(name)] = name
    ascii_name = prefix.encode("ascii")[:60]
    head[296:296 + len(ascii_name)] = ascii_name
    return bytes(head) + payload


def header_blob(title, seconds, size):
    blob = bytearray(296)
    struct.pack_into("<IIQI", blob, 0, 6, size, 0x0102030405060708, seconds)
    text = title.encode("utf-16-le")[:258]
    blob[36:36 + len(text)] = text
    return bytes(blob)


def manifest_blob(prefix):
    out = b""
    for name in (prefix, prefix, "Save Game Data", "Save Game Header"):
        raw = name.encode("ascii")
        out += struct.pack("<I", len(raw)) + raw
    return out


def profile_payload(motion_blur, sharpen):
    root = {
        key("versionMajor"): 6,
        key("versionMinor"): 0,
        key("camera"): {key("accessibility"): {key("motionBlurStrength"): motion_blur}},
        key("display"): {key("sharpenIntensity"): sharpen},
    }
    text = json.dumps({key("root"): root}, indent=4).replace("\n", "\r\n")
    return text.encode("utf-8") + b"\x00\x00"


def write_container(folder, container, version, title, seconds, payload):
    prefix = container.split("~", 1)[0]
    target = os.path.join(folder, container, version)
    os.makedirs(target, exist_ok=True)
    data = data_blob(prefix, title, seconds, payload)
    for name, content in (("0", data), ("1", header_blob(title, seconds, len(data))),
                          ("manifest", manifest_blob(prefix))):
        with open(os.path.join(target, name), "wb") as handle:
            handle.write(content)


# (container, version, title, Unix time, payload)
CONTAINERS = (
    ("Player~0123456789abcdef", "v7", "Player", 1793000000, b"constructed player record\n" * 12),
    ("SARC0000~1111111111111111", "v2", "Island Road - Day 3", 1792900000, b"constructed slot zero\n" * 20),
    ("SARC0001~2222222222222222", "v2", "Downtown - Day 1", 1792000000, b"constructed slot one, old\n" * 18),
    ("SARC0001~2222222222222222", "v10", "Downtown - Day 5", 1793100000, b"constructed slot one\n" * 22),
    ("SARC0015~ffffffffffffffff", "v51", "(Autosave) Coast - Day 6", 1793200000, b"constructed autosave\n" * 16),
    ("SettingsProfileSettings~abcdefabcdef0123", "v8", "Settings", 1793050000, profile_payload(0, 1.0)),
)


def build(root):
    """Write the constructed data folder (the folder that holds 7952987A) into root."""
    folder = os.path.join(root, TITLE_ID, "saves", USER)
    for container, version, title, seconds, payload in CONTAINERS:
        write_container(folder, container, version, title, seconds, payload)
    return root


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "data")
    build(target)
    print("wrote", target)
