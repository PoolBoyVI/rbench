# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""source_build: the plan (ref resolution, package detection, preflight, the exact commands) against a local GitHub
stand-in; builds replayed from constructed tool outputs (tests/fixtures/cargo), with the failures in plain words,
cancel and the build-id check; the Job-object command runner on the test's own Python children. No runner is ever
built: git, rustup and cargo are never started here."""
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "fixtures", "pe"))
sys.path.insert(0, os.path.join(HERE, "fixtures", "github"))
sys.path.insert(0, os.path.join(HERE, "fixtures", "forge"))

from rbench import fetch, forge, github, inspect_exe, library, source_build, winutil  # noqa: E402
import forge_fixtures as ff  # noqa: E402
import github_fixtures as fx  # noqa: E402
import pe_builder  # noqa: E402

CARGO = os.path.join(HERE, "fixtures", "cargo")
REPO = "example-owner/example-runner"
TAG_COMMIT = hashlib.sha1(b"constructed example-runner v0.7.6").hexdigest()
MAIN_COMMIT = hashlib.sha1(b"constructed example-runner main").hexdigest()
OTHER_COMMIT = hashlib.sha1(b"constructed example-runner other").hexdigest()
BUILD_RS = ('fn main() {\n    println!("cargo:rustc-link-arg-bins=/EXPORT:D3D12SDKVersion");\n'
            '    println!("cargo:rerun-if-env-changed=ALDER_BUILD_ID");\n}\n')
LAUNCHER_BUILD_RS = 'fn main() {\n    println!("cargo:rerun-if-env-changed=ALDER_BUILD_ID");\n}\n'
REPO_FILES = {
    "apps/larp/build.rs": BUILD_RS,
    "apps/larp/Cargo.toml": '[package]\nname = "larp"\nversion = "0.7.6"\n\n[[bin]]\nname = "alder"\n'
                            'path = "src/main.rs"\n',
    "apps/larp/src/main.rs": "fn main() {}\n",
    "desktop/src-tauri/build.rs": LAUNCHER_BUILD_RS,
    "desktop/src-tauri/Cargo.toml": '[package]\nname = "launcher"\nversion = "0.1.0"\n',
    "crates/render/Cargo.toml": '[package]\nname = "render"\n',
    "rust-toolchain.toml": '[toolchain]\nchannel = "1.98.1"\nprofile = "minimal"\n'
                           'targets = ["x86_64-pc-windows-msvc"]\n',
    "Cargo.lock": "version = 4\n" + "".join('\n[[package]]\nname = "crate-%d"\nversion = "1.0.0"\n' % index
                                            for index in range(6)),
    "Cargo.toml": '[workspace]\nmembers = ["apps/larp", "crates/render"]\n',
}
EXPECTED_KINDS = {
    "git-repo-not-found.txt": "repo-missing", "git-no-network.txt": "network", "git-bad-commit.txt": "commit-missing",
    "rustup-toolchain-missing.txt": "toolchain", "cargo-fetch-network.txt": "network",
    "cargo-build-linker.txt": "msvc", "cargo-build-dxc.txt": "dxc", "cargo-build-shader.txt": "shader",
    "cargo-build-locked.txt": "locked", "cargo-build-compile-error.txt": "compile",
    "cargo-build-disk-full.txt": "disk-full", "cargo-build-antivirus.txt": "blocked",
}
PLAIN_WORDS = {
    "repo-missing": "does not exist or is private", "network": "network failed", "commit-missing": "no longer in",
    "toolchain": "rustup toolchain install 1.98.1", "msvc": "Microsoft C++ build tools are missing",
    "dxc": "DirectX shader compiler (dxc.exe) was not found", "shader": "A shader of the project did not compile",
    "locked": "Cargo.lock does not match", "compile": "does not compile at this commit (error[E0425]",
    "disk-full": "The disk is full", "blocked": "most likely by antivirus",
}


def fixture_lines(name):
    with open(os.path.join(CARGO, name), encoding="utf-8") as handle:
        return handle.read().splitlines()


def pkt(line):
    data = line.encode("utf-8")
    return b"%04x" % (len(data) + 4) + data


def refs_body(tags, branches):
    lines = [pkt("# service=git-upload-pack\n"), b"0000",
             pkt("%s HEAD\0symref=HEAD:refs/heads/main agent=git/constructed\n" % branches["main"])]
    lines += [pkt("%s refs/heads/%s\n" % (sha, name)) for name, sha in sorted(branches.items())]
    lines += [pkt("%s refs/tags/%s\n" % (sha, name)) for name, sha in sorted(tags.items())]
    return b"".join(lines + [b"0000"])


class ToolsBase(unittest.TestCase):
    """A temporary library and a constructed set of build tools (empty stand-in files, never started)."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rb-src-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.cfg = {"work_dir": os.path.join(self.root, "data")}
        os.makedirs(self.cfg["work_dir"])
        self.lib = library.library_dir(self.cfg)
        tools = os.path.join(self.root, "tools")
        x86 = os.path.join(self.root, "pf86")
        home = os.path.join(self.root, "home")
        for name in ("git.exe", "rustup.exe", "cargo.exe"):
            pe_builder.write_file(os.path.join(tools, name), b"MZ constructed stand-in")
        pe_builder.write_file(os.path.join(x86, "Microsoft Visual Studio", "2022", "BuildTools", "VC", "Tools", "MSVC",
                                           "14.44.35207", "bin", "Hostx64", "x64", "link.exe"), b"MZ stand-in")
        pe_builder.write_file(os.path.join(x86, "Microsoft Visual Studio", "2019", "BuildTools", "VC", "Tools", "MSVC",
                                           "14.27.29110", "bin", "Hostx64", "x64", "link.exe"), b"MZ stand-in")
        pe_builder.write_file(os.path.join(x86, "Windows Kits", "10", "bin", "10.0.22621.0", "x64", "dxc.exe"), b"MZ")
        pe_builder.write_file(os.path.join(x86, "Windows Kits", "10", "bin", "10.0.26100.0", "x64", "dxc.exe"), b"MZ")
        os.makedirs(os.path.join(home, ".rustup", "toolchains", "1.98.1-x86_64-pc-windows-msvc"))
        self.tools, self.x86, self.home = tools, x86, home
        self.env = {"PATH": tools, "ProgramFiles(x86)": x86, "ProgramFiles": os.path.join(self.root, "pf"),
                    "USERPROFILE": home, "SystemRoot": os.environ.get("SystemRoot", ""),
                    "LARP_DATA_DIR": "inherited", "BIRCH_CACHE_DIR": "inherited", "OTHER_BUILD_ID": "inherited"}
        patcher = mock.patch.object(source_build, "_free_bytes", return_value=100 << 30)
        patcher.start()
        self.addCleanup(patcher.stop)


class Preflight(ToolsBase):
    def test_everything_present(self):
        found = source_build.preflight(self.cfg, "1.98.1", self.env, run_vswhere=False)
        self.assertTrue(found["ok"], found["needs"])
        self.assertEqual(found["needs"], [])
        self.assertTrue(found["toolchain_installed"])
        self.assertEqual(found["tools"]["git"].lower(), os.path.join(self.tools, "git.exe").lower())
        self.assertIn("14.44.35207", found["tools"]["link"])
        self.assertIn("10.0.26100.0", found["tools"]["dxc"])
        self.assertEqual([item["name"] for item in found["items"]],
                         ["git", "rustup", "msvc", "dxc", "disk", "toolchain"])

    def test_what_was_found_is_text_for_the_user(self):
        # Live: the dialog showed "disk: 15971524608, enough free space".
        low = "%s GB free on the library's drive; a build needs at least 5 GB"
        for free, shown in ((15971524608, ("14.8 GB", "enough free space", True)),
                            (5 << 30, ("5.0 GB", "enough free space", True)),
                            ((5 << 30) - (1 << 29), (None, low % "4.5", False)),
                            ((5 << 30) - 1, (None, low % "4.9", False)),            # never "5.0 GB, at least 5 GB"
                            (None, (None, "the free space could not be read", True))):
            with self.subTest(free=free), mock.patch.object(source_build, "_free_bytes", return_value=free):
                found = source_build.preflight(self.cfg, "1.98.1", self.env, run_vswhere=False)
                items = {item["name"]: (item["found"], item["detail"], item["ok"]) for item in found["items"]}
                self.assertEqual((items["disk"], found["free_bytes"]), (shown, free))
                for name, (what, detail, _ok) in items.items():
                    self.assertIsInstance(what, (str, type(None)), name)
                    self.assertIsInstance(detail, str, name)

    def test_missing_tools_are_named_with_their_installers(self):
        env = {"PATH": os.path.join(self.root, "empty"), "USERPROFILE": os.path.join(self.root, "nobody")}
        with mock.patch.object(source_build, "_free_bytes", return_value=1 << 30):
            found = source_build.preflight(self.cfg, "1.98.1", env, run_vswhere=False)
        self.assertFalse(found["ok"])
        needs = {need["name"]: need for need in found["needs"]}
        self.assertEqual(sorted(needs), ["disk", "dxc", "git", "msvc", "rustup", "toolchain"])
        self.assertEqual(needs["git"]["winget"], "Git.Git")
        self.assertEqual(needs["rustup"]["winget"], "Rustlang.Rustup")
        self.assertEqual(needs["msvc"]["winget"], "Microsoft.VisualStudio.2022.BuildTools")
        self.assertTrue(needs["dxc"]["url"].startswith("https://"))
        self.assertFalse(needs["toolchain"]["blocking"])
        self.assertIn("at least 5 GB", needs["disk"]["detail"])

    def test_dxc_variable_and_old_msvc(self):
        named = pe_builder.write_file(os.path.join(self.root, "sdk", "dxc.exe"), b"MZ")
        self.assertEqual(source_build.find_dxc(dict(self.env, DXC=named)), named)
        shutil.rmtree(os.path.join(self.x86, "Microsoft Visual Studio", "2022"))
        found = source_build.preflight(self.cfg, None, self.env, run_vswhere=False)
        self.assertFalse(found["ok"])
        self.assertIn("older than 14.28", [need for need in found["needs"] if need["name"] == "msvc"][0]["detail"])

    def test_rustup_in_its_default_folder(self):
        os.remove(os.path.join(self.tools, "rustup.exe"))
        os.remove(os.path.join(self.tools, "cargo.exe"))
        for name in ("rustup.exe", "cargo.exe"):
            pe_builder.write_file(os.path.join(self.home, ".cargo", "bin", name), b"MZ")
        found = source_build.preflight(self.cfg, "1.98.1", self.env, run_vswhere=False)
        self.assertTrue(found["ok"], found["needs"])
        self.assertTrue(found["tools"]["cargo"].startswith(os.path.join(self.home, ".cargo", "bin")))

    def test_windows_sdk_version_of_dxc(self):
        self.assertEqual(source_build.sdk_version(os.path.join(self.x86, "Windows Kits", "10", "bin", "10.0.26100.0",
                                                               "x64", "dxc.exe")), "10.0.26100.0")
        self.assertEqual(source_build.sdk_version(os.path.join(self.tools, "dxc.exe")), "other")
        self.assertIsNone(source_build.sdk_version(None))
        found = source_build.preflight(self.cfg, "1.98.1", self.env, run_vswhere=False)
        self.assertEqual((found["msvc_version"], found["sdk_version"]), ("14.44.35207", "10.0.26100.0"))

    def test_this_pc_read_only(self):
        found = source_build.preflight(self.cfg, None)
        self.assertEqual({item["name"] for item in found["items"]}, {"git", "rustup", "msvc", "dxc", "disk"})
        self.assertIsInstance(found["ok"], bool)


class Analysis(unittest.TestCase):
    def test_package_bin_build_id_toolchain_and_crates(self):
        found = source_build.analyse_sources(REPO_FILES)
        self.assertEqual(found, {"package": "larp", "bin": "alder", "build_rs": "apps/larp/build.rs",
                                 "build_id_env": "ALDER_BUILD_ID", "toolchain": "1.98.1", "crates": 6,
                                 "problems": []})

    def test_bin_defaults_to_the_package(self):
        files = dict(REPO_FILES)
        files["apps/larp/Cargo.toml"] = '[package]\nname = "birch"\n'
        files["rust-toolchain.toml"] = None
        del files["rust-toolchain.toml"]
        files["rust-toolchain"] = "1.97.0\n"
        found = source_build.analyse_sources(files)
        self.assertEqual((found["package"], found["bin"], found["toolchain"]), ("birch", "birch", "1.97.0"))

    def test_problems(self):
        files = {path: text for path, text in REPO_FILES.items() if path != "apps/larp/build.rs"}
        self.assertIn("not a runner of the family", source_build.analyse_sources(files)["problems"][0])
        files = dict(REPO_FILES, **{"apps/other/build.rs": BUILD_RS, "apps/other/src/main.rs": ""})
        self.assertIn("several build.rs", source_build.analyse_sources(files)["problems"][0])
        # Live: a repository whose library crate carries the export beside the program's own crate was refused.
        # Of several, the one crate that builds a program is the runner.
        workspace = {"apps/some/build.rs": BUILD_RS, "apps/some/Cargo.toml": "[package]\nname = \"some\"\n",
                     "apps/some/src/main.rs": "", "crates/some-gpu/build.rs": BUILD_RS,
                     "crates/some-gpu/Cargo.toml": "[package]\nname = \"some-gpu\"\n",
                     "Cargo.lock": REPO_FILES.get("Cargo.lock", ""), "rust-toolchain.toml": REPO_FILES.get("rust-toolchain.toml", "")}
        found = source_build.analyse_sources(workspace)
        self.assertEqual((found["build_rs"], found["package"]), ("apps/some/build.rs", "some"))
        self.assertFalse(any("several build.rs" in text for text in found["problems"]), found["problems"])
        named = dict(workspace)
        del named["apps/some/src/main.rs"]
        named["apps/some/Cargo.toml"] += "[[bin]]\nname = \"some\"\n"
        self.assertEqual(source_build.analyse_sources(named)["build_rs"], "apps/some/build.rs")
        two = dict(workspace, **{"crates/some-gpu/src/main.rs": ""})         # two programs: still the user's call
        self.assertIn("several build.rs", source_build.analyse_sources(two)["problems"][0])
        files = {path: text for path, text in REPO_FILES.items() if path != "Cargo.lock"}
        self.assertIn("--locked", source_build.analyse_sources(files)["problems"][0])

    def test_a_source_rbench_cannot_build_in_plain_words(self):
        instead = ("Add a release instead (Download release), or build it yourself and pick the program in your "
                   "build's folder (Pick program).")
        # Live: a repository with the runner and a second program that carries the same export.
        two = dict(REPO_FILES, **{"apps/other/build.rs": BUILD_RS, "apps/other/src/main.rs": ""})
        self.assertEqual(source_build.source_words(two), {
            "cause": "several", "advice": instead,
            "headline": "rbench cannot build this source by itself: it holds more than one program that could be "
                        "the runner, and rbench cannot tell which one is."})
        none = {path: text for path, text in REPO_FILES.items() if path != "apps/larp/build.rs"}
        self.assertEqual(source_build.source_words(none), {
            "cause": "none",
            "headline": "rbench cannot build this source by itself: it does not look like the source of a runner "
                        "rbench can fly.",
            "advice": "Check that the address is the runner's own repository. If it is, add a release instead "
                      "(Download release), or build it yourself and pick the program in your build's folder (Pick "
                      "program)."})
        unlocked = {path: text for path, text in REPO_FILES.items() if path != "Cargo.lock"}
        nameless = dict(REPO_FILES, **{"apps/larp/Cargo.toml": "[workspace]\n"})
        for files in (unlocked, nameless):
            self.assertEqual(len(source_build.analyse_sources(files)["problems"]), 1)
            self.assertEqual(source_build.source_words(files), {
                "cause": "incomplete", "advice": instead,
                "headline": "rbench cannot build this source by itself: a file that the build needs is missing or "
                            "incomplete."})
        # When several causes meet, which program is the runner comes first.
        both = {path: text for path, text in two.items() if path != "Cargo.lock"}
        self.assertEqual(len(source_build.analyse_sources(both)["problems"]), 2)
        self.assertEqual(source_build.source_words(both)["cause"], "several")
        neither = {path: text for path, text in none.items() if path != "Cargo.lock"}
        self.assertEqual(source_build.source_words(neither)["cause"], "none")
        # The problems follow as they always were, with the repository and the ref.
        problems = source_build.analyse_sources(two)["problems"]
        self.assertEqual(problems, ["several build.rs export D3D12SDKVersion (apps/larp/build.rs, "
                                    "apps/other/build.rs): rbench cannot tell which program is the runner"])
        words = source_build.source_words(two)
        self.assertEqual(source_build.source_refusal(two, problems, REPO, "v0.7.6"),
                         "%s %s Details: %s at v0.7.6: %s" % (words["headline"], words["advice"], REPO, problems[0]))
        for files in (two, none, unlocked):
            text = "%(headline)s %(advice)s" % source_build.source_words(files)
            self.assertNotRegex(text, r"(?i)build\.rs|cargo|d3d12|export|--locked|crate")

    def test_local_files_skip_target_and_git(self):
        root = tempfile.mkdtemp(prefix="rb-src-local-")
        self.addCleanup(shutil.rmtree, root, True)
        for path, text in REPO_FILES.items():
            pe_builder.write_file(os.path.join(root, *path.split("/")), text)
        pe_builder.write_file(os.path.join(root, "target", "debug", "build.rs"), BUILD_RS)
        pe_builder.write_file(os.path.join(root, ".git", "build.rs"), BUILD_RS)
        files = source_build.local_files(root)
        self.assertEqual(source_build.analyse_sources(files)["package"], "larp")
        self.assertNotIn("crates/render/Cargo.toml", files)


NEWER = 640                                     # a Direct3D 12 runtime that rbench does not have
AGILITY = "apps/larp/src/agility.rs"
EXPORT = "#[unsafe(no_mangle)]\n#[used]\npub static D3D12SDKVersion: u32 = %s;\n"
NO_RUNTIME = ("the program asks for version 640 of the Direct3D 12 runtime, and rbench has only 620 and 621. If a "
              "release holds the program with its D3D12 folder, add that (Download release). If not, set the runner up "
              "with its own launcher or installer, then add the program from that folder with Pick program: rbench "
              "uses the D3D12 folder that lies beside it there")


def with_files(**named):
    """REPO_FILES with other source files: named by the last part of their path."""
    places = {"agility": AGILITY, "main": "apps/larp/src/main.rs", "parts": "crates/parts/src/lib.rs",
              "gpu": "crates/render/src/draw.rs", "script": "apps/larp/build.rs", "tests": "apps/larp/tests/gpu.rs",
              "probe": "apps/larp/src/bin/probe.rs", "viewer": "tools/viewer/src/main.rs"}
    return dict(REPO_FILES, **{places[name]: text for name, text in named.items()})


class RuntimeAskedFor(unittest.TestCase):
    """The Direct3D 12 runtime that a project's program will ask for, read from its source before a build."""

    def asked(self, **named):
        found = source_build.sdk_asked(with_files(**named), "apps/larp/build.rs")
        return found and found[0]

    def test_the_number_in_the_line_that_makes_the_export(self):
        self.assertEqual(source_build.sdk_asked(with_files(agility=EXPORT % NEWER), "apps/larp/build.rs"),
                         (NEWER, AGILITY))
        for text in ("#[no_mangle] pub static D3D12SDKVersion: u32 = 640;", "    pub static mut D3D12SDKVersion : "
                     "u32=640_u32 ;", "pub(crate) static D3D12SDKVersion: AtomicU32 = AtomicU32::new(640);",
                     "pub static D3D12SDKVersion: std::sync::atomic::AtomicU32 =\n    std::sync::atomic::AtomicU32"
                     "::new(640); // 1.640.2", "/// once 620\n// pub static D3D12SDKVersion: u32 = 620;\n"
                     + EXPORT % NEWER, "const SDK: u32 = 640;\n" + EXPORT % "SDK",
                     "const SDK: usize = 640;\n" + EXPORT % "SDK as u32"):
            with self.subTest(text=text):
                self.assertEqual(self.asked(main=text), NEWER)

    def test_a_constant_of_another_file(self):
        parts = "pub mod x;\npub const D3D12_SDK: u32 = 640;\n"
        self.assertEqual(self.asked(agility=EXPORT % "parts::D3D12_SDK", parts=parts), NEWER)
        for use in ("parts::D3D12_SDK", "crate::{gpu, parts::{x, D3D12_SDK}}"):
            self.assertEqual(self.asked(agility="use %s;\n%s" % (use, EXPORT % "D3D12_SDK"), parts=parts), NEWER, use)
        self.assertEqual(self.asked(agility=EXPORT % "crate::draw::SDK", gpu="pub const SDK: u32 = FIRST;\npub const "
                                    "FIRST: u32 = 640;", parts="pub const SDK: u32 = 1;"), NEWER)

    def test_what_cannot_be_told_for_sure_is_left_to_the_build(self):
        for named in ({}, {"agility": EXPORT % "version()"}, {"agility": EXPORT % "SDK"}, {"agility": EXPORT % "SDK",
                      "gpu": "const SDK: u32 = 640;", "parts": "const SDK: u32 = 620;"},
                      {"agility": EXPORT % NEWER, "main": EXPORT % 620},
                      {"agility": "// " + EXPORT.splitlines()[2] % NEWER}, {"tests": EXPORT % NEWER},
                      {"agility": 'extern "C" { static D3D12SDKVersion: u32; }'},
                      {"agility": EXPORT % "A", "main": "const A: u32 = B; const B: u32 = A;"},
                      # A crate from elsewhere has the constant, and a file of the project one of the same name.
                      {"agility": "use d3d12_rt::SDK;\n" + EXPORT % "SDK", "gpu": "pub const SDK: u32 = 640;"},
                      {"agility": "use d3d12_rt::*;\n" + EXPORT % "SDK", "gpu": "pub const SDK: u32 = 640;"},
                      {"agility": EXPORT % "d3d12_rt::draw::SDK", "gpu": "pub const SDK: u32 = 640;"},
                      {"agility": EXPORT % "parts::SDK", "parts": "pub const SDK: u32 = 17;"},
                      # The line is not the runner's: an old one, one for tests, or that of another program.
                      {"agility": "/* The old way:\n%s*/\nd3d12_rt::export!(620);" % (EXPORT % NEWER)},
                      {"agility": "#[cfg(test)]\nmod tests {\n%s}\n" % (EXPORT % NEWER)},
                      {"probe": EXPORT % NEWER}, {"viewer": EXPORT % NEWER}):
            with self.subTest(named=named):
                self.assertIsNone(self.asked(**named))
        # A library beside the runner has the line for its own tests: the runner's own says what counts.
        self.assertEqual(self.asked(agility=EXPORT % NEWER, gpu=EXPORT % 620), NEWER)
        self.assertEqual(self.asked(gpu=EXPORT % NEWER), NEWER, "the runner's own crate has none")

    def refusal(self, files, target="no-such-folder"):
        return source_build.runtime_refusal(files, "apps/larp/build.rs", target, REPO, "v0.7.6")

    def test_the_refusal_says_what_to_do(self):
        self.assertEqual(self.refusal(with_files(agility=EXPORT % NEWER)), (
            "rbench does not build this source, because it could not use the program: %s. Details: %s at v0.7.6: "
            "D3D12SDKVersion is 640 in %s") % (NO_RUNTIME, REPO, AGILITY))
        self.assertIsNone(self.refusal(with_files(agility=EXPORT % 620)))
        self.assertIsNone(self.refusal(REPO_FILES), "not told by the source")

    def test_a_build_that_may_bring_the_runtime_itself_goes_on(self):
        newer = with_files(agility=EXPORT % NEWER)
        copies = BUILD_RS.replace("}\n", '    copy("vendor/D3D12/", out.join("D3D12"));\n}\n')
        for more in ({"vendor/bin/x64/D3D12Core.dll": ""}, {"apps/larp/build.rs": copies},
                     {"crates/render/build.rs": 'fn main() { fetch("Microsoft.Direct3D.D3D12"); }'},
                     {"apps/larp/build/copy.rs": 'const FILE: &str = "D3D12Core.dll";'},
                     {"apps/larp/build.rs": BUILD_RS + '#[path = "src/bring.rs"] mod bring;',
                      "apps/larp/src/bring.rs": "// \nconst AGILITY: &str = env!(\"X\");"},
                     {"Cargo.lock": REPO_FILES["Cargo.lock"] + '\n[[package]]\nname = "some-agility-sdk"\n'}):
            with self.subTest(more=more):
                self.assertIsNone(self.refusal(dict(newer, **more)))
        # The build script calls a crate that does it: one of the project, or one from elsewhere with such a name.
        calls = BUILD_RS.replace("}\n", "    %s::bring();\n}\n")
        lock = REPO_FILES["Cargo.lock"] + '\n[[package]]\nname = "build-support"\nversion = "0.1.0"\n\n[[package]]\n' \
            'name = "winres"\nversion = "0.1.0"\nsource = "registry+https://example.org"\n'
        bring = 'mod %s;\npub fn bring() { copy("%s"); }'
        for more in ({"apps/larp/build.rs": calls % "build_support",
                      "crates/build-support/src/lib.rs": bring % ("fetch", "D3D12Core.dll")},
                     {"apps/larp/build.rs": calls % "build_support", "crates/build-support/src/lib.rs": "mod fetch;",
                      "crates/build-support/src/fetch.rs": bring % ("x", "D3D12Core.dll")},
                     {"apps/larp/build.rs": calls % "build_support", "Cargo.lock": lock,        # its folder: support
                      "crates/support/src/lib.rs": bring % ("fetch", "D3D12Core.dll")},
                     {"apps/larp/build.rs": calls % "d3d12_redist"}):
            with self.subTest(more=more):
                self.assertIsNone(self.refusal(dict(newer, **more)))
        self.assertIsNotNone(self.refusal(dict(newer, **{
            "apps/larp/build.rs": calls % "winres::new();\n    build_support", "Cargo.lock": lock,
            "crates/build-support/src/lib.rs": bring % ("icon", "alder.ico")})), "crates that bring something else")
        # What every such project has in its build script brings nothing.
        plain = ("//! The D3D12 loader finds the Agility SDK's D3D12Core.dll by these.\n" + BUILD_RS
                 + 'const LATE: &str = "cargo:rustc-link-arg-bins=/DELAYLOAD:d3d12.dll"; // the agility way\n')
        self.assertIsNotNone(self.refusal(dict(newer, **{"apps/larp/build.rs": plain})))
        # It lies beside the program from an earlier build: the next one takes it (library.plan_payload).
        target = tempfile.mkdtemp(prefix="rb-src-target-")
        self.addCleanup(shutil.rmtree, target, True)
        beside = os.path.join(target, "x86_64-pc-windows-msvc", "release", "D3D12", "D3D12Core.dll")
        pe_builder.write_file(beside, pe_builder.d3d12_core_pe(620))
        self.assertIsNotNone(self.refusal(newer, target))
        pe_builder.write_file(beside, pe_builder.d3d12_core_pe(NEWER))
        self.assertIsNone(self.refusal(newer, target))


def locked(**needs):
    """A Cargo.lock in which each of these packages of the project (some_name: some-name) needs those named for it."""
    return "version = 4\n" + "".join(
        '\n[[package]]\nname = "%s"\nversion = "0.1.0"\ndependencies = [\n%s]\n'
        % (name.replace("_", "-"), "".join(' "%s",\n' % need for need in wanted)) for name, wanted in needs.items())


def crate(name, more=""):
    return '[package]\nname = "%s"\nversion = "0.1.0"\n%s' % (name, more)


class WhoseScript(unittest.TestCase):
    """Only the build scripts of the runner and of what it needs run in its build: what another one of the project
    brings is not there. Each project is looked at as before the clone, file by file, and as a checkout."""

    BRINGS = 'fn main() {\n    copy("vendor/D3D12", out.join("D3D12"));\n}\n'
    PLAIN = "fn main() {}\n"
    # The runner needs render, which needs paint, and its build script a crate that lies in crates/helper. The viewer is
    # another program of the same workspace, and the launcher has a workspace of its own, with a crate named render too.
    PROJECT = dict(with_files(agility=EXPORT % NEWER), **{
        "Cargo.toml": '[workspace]\nmembers = ["apps/*", "crates/*"]\n\n[workspace.dependencies]\n'
                      'render = { path = "crates/render" }\n'
                      'help = { path = "crates/helper", package = "build-help" }\n',
        "Cargo.lock": locked(larp=["render", "build-help", "winres 0.1.0"], render=["paint"], paint=[], build_help=[],
                             viewer=["some-agility-sdk"], some_agility_sdk=[])
        + '\n[[package]]\nname = "winres"\nversion = "0.1.0"\nsource = "registry+https://example.org"\n',
        "apps/larp/Cargo.toml": crate("larp", "\n[target.'cfg(windows)'.dependencies]\nrender.workspace = true\n\n"
                                              '[build-dependencies]\nhelp.workspace = true\nwinres = "0.1"\n'),
        "apps/viewer/Cargo.toml": crate("viewer"), "apps/viewer/build.rs": PLAIN, "apps/viewer/src/main.rs": PLAIN,
        "crates/render/Cargo.toml": crate("render", '\n[dependencies]\npaint = { path = "../paint" }\n'),
        "crates/render/build.rs": PLAIN, "crates/render/src/lib.rs": "",
        "crates/paint/Cargo.toml": crate("paint"), "crates/paint/src/lib.rs": "",
        "crates/helper/Cargo.toml": crate("build-help"), "crates/helper/src/lib.rs": 'pub fn icon() { copy("a.ico"); }',
        "launcher/Cargo.toml": '[workspace]\nmembers = ["app", "crates/render"]\n',
        "launcher/app/Cargo.toml": crate("launcher"), "launcher/app/build.rs": PLAIN,
        "launcher/crates/render/Cargo.toml": crate("render"), "launcher/crates/render/build.rs": PLAIN,
    })

    def both(self, more):
        """Whether the project with these files is refused; the same before the clone and in the checkout."""
        files = {path: text for path, text in dict(self.PROJECT, **more).items() if text is not None}
        root = tempfile.mkdtemp(prefix="rb-src-whose-")
        self.addCleanup(shutil.rmtree, root, True)
        for path, text in files.items():
            pe_builder.write_file(os.path.join(root, *path.split("/")), text)
        self.read = []
        site = mock.Mock(tree=lambda *_: [{"path": path, "type": "blob"} for path in files],
                         file_at=lambda _repo, _commit, path, *_: self.read.append(path) or files[path].encode("utf-8"))
        with mock.patch.object(github, "site", return_value=site):
            before = source_build.remote_files(REPO, TAG_COMMIT)
        self.found = (before, source_build.local_files(root))
        said = [source_build.runtime_refusal(found, "apps/larp/build.rs", "no-such-folder", REPO, "v0.7.6")
                for found in self.found]
        self.assertEqual(said[0], said[1])
        self.assertEqual(len(self.read), len(set(self.read)), "a file is asked for once")
        return bool(said[0])

    def test_a_script_of_another_program_brings_the_runner_nothing(self):
        # Live: a build was offered, because the launcher of the project (a workspace of its own) names "d3d12" in its
        # build script. After the build the runner would have been refused.
        for more in ({}, {"launcher/app/build.rs": self.BRINGS}, {"apps/viewer/build.rs": self.BRINGS},
                     {"launcher/crates/render/build.rs": self.BRINGS},
                     {"launcher/larp/build.rs": self.BRINGS, "launcher/larp/Cargo.toml": crate("larp")},
                     {"apps/viewer/build/copy.rs": self.BRINGS}, {"tools/pack/copy.rs": self.BRINGS,
                                                                 "tools/pack/Cargo.toml": crate("pack")},
                     {"apps/viewer/build.rs": 'include!("../../crates/paint/src/bring.rs");',
                      "crates/paint/src/bring.rs": self.BRINGS}):
            with self.subTest(more=more):
                self.assertTrue(self.both(more))
        # The Cargo.toml files that tell it are read for another runtime than the setup's, and only then.
        self.both({"tools/pack/copy.rs": self.BRINGS, "tools/pack/Cargo.toml": crate("pack")})
        plain = [path for path in self.read if path in ("Cargo.toml", "tools/pack/Cargo.toml")]
        self.assertEqual((plain, "tools/pack/copy.rs" in self.read, "crates/paint/Cargo.toml" in self.read),
                         (["Cargo.toml", "tools/pack/Cargo.toml"], False, False))
        self.assertFalse(self.both({AGILITY: EXPORT % 620}))
        self.assertNotIn("Cargo.toml", self.read)

    def test_a_script_that_can_run_may_bring_it(self):
        help_it = 'fn main() {\n    %s\n}\n' + BUILD_RS
        for more in ({"apps/larp/build.rs": BUILD_RS + self.BRINGS}, {"crates/render/build.rs": self.BRINGS},
                     {"crates/paint/build.rs": self.BRINGS},                    # what it needs needs it
                     {"crates/render/steps/copy.rs": self.BRINGS},
                     {"src/render/build.rs": self.BRINGS, "src/render/Cargo.toml": crate("render"),
                      "Cargo.toml": self.PROJECT["Cargo.toml"].replace("crates/render", "src/render")},
                     {"vendor/x64/D3D12Core.dll": "MZ"}, {"launcher/D3D12/D3D12Core.dll": "MZ"},
                     # The crate that the script calls, by the name it has for it: its folder has another one.
                     {"apps/larp/build.rs": help_it % "help::bring();", "crates/helper/src/lib.rs": self.BRINGS},
                     {"crates/helper/src/bring.rs": self.BRINGS}, {"crates/helper/src/lib.rs": None},
                     # A file of a program that is not built, which the runner's script takes in.
                     {"apps/larp/build.rs": BUILD_RS + '#[path = "../viewer/build/copy.rs"] mod copy;',
                      "apps/viewer/build/copy.rs": self.BRINGS},
                     # One that takes in the file beside it, which no script names.
                     {"apps/larp/build.rs": BUILD_RS + '#[path = "../viewer/common.rs"] mod common;',
                      "apps/viewer/common.rs": "mod copy;", "apps/viewer/copy.rs": self.BRINGS},
                     {"Cargo.lock": locked(larp=["render", "agility-files"], render=[], agility_files=[])}):
            with self.subTest(more=more):
                self.assertFalse(self.both(more))
        # A crate that the called one needs, and calls by a name of its own.
        lock = self.PROJECT["Cargo.lock"].replace('name = "build-help"\nversion = "0.1.0"\ndependencies = [\n',
                                                  'name = "build-help"\nversion = "0.1.0"\ndependencies = [\n "deep",\n')
        deep = {"Cargo.lock": lock + locked(deep=[]).partition("\n")[2],
                "apps/larp/build.rs": help_it % "help::bring();",
                "crates/helper/Cargo.toml": crate("build-help", '\n[dependencies]\n'
                                                                'nick = { path = "../deep", package = "deep" }\n'),
                "crates/helper/src/lib.rs": "pub fn bring() { nick::bring() }"}
        for folder, text, refused in (("deep", self.BRINGS, False), ("deep", self.PLAIN, True),
                                      ("other", self.PLAIN, False)):            # which folder it is cannot be told
            with self.subTest(folder=folder, text=text):
                self.assertEqual(self.both(dict(deep, **{"crates/%s/Cargo.toml" % folder: crate("deep"),
                                                         "crates/%s/src/lib.rs" % folder: text})), refused)

    def test_a_runtime_that_rbench_can_fetch_is_offered(self):
        # The same look says whether the build surely lacks it: then the plan says so, and it is fetched before cargo.
        for more, lacks in (({}, True), ({"launcher/app/build.rs": self.BRINGS}, True),
                            ({"apps/viewer/build.rs": self.BRINGS}, True),
                            ({"crates/paint/build.rs": self.BRINGS}, False)):
            with self.subTest(more=more):
                self.assertFalse(self.both(dict(more, **{AGILITY: EXPORT % 621})))
                self.assertEqual([source_build.runtime_missing(found, "apps/larp/build.rs", "no-such-folder")
                                  for found in self.found], [(621, AGILITY) if lacks else None] * 2)

    def test_the_mark_that_some_editors_put_before_a_text(self):
        # cargo skips it; rbench found no package in such a file.
        marked = {path: "\ufeff" + self.PROJECT[path] for path in ("apps/larp/Cargo.toml", "apps/larp/build.rs")}
        self.assertTrue(self.both(marked))
        self.assertEqual([source_build.analyse_sources(found)["package"] for found in self.found], ["larp"] * 2)

    def test_a_path_that_git_cannot_hold_ends_the_look(self):
        # A site can list any text: nothing lies above "/", and the look for a Cargo.toml went on there for ever.
        steps = []

        def dirname(path, real=posixpath.dirname):
            steps.append(path)
            self.assertLess(len(steps), 100, "it does not end")
            return real(path)

        for path in ("/evil/x.rs", "//x.rs", "/x.rs"):
            for there, found in (({"Cargo.toml"}, "Cargo.toml"), (set(), None)):
                steps.clear()
                with self.subTest(path=path), mock.patch.object(posixpath, "dirname", dirname):
                    self.assertEqual(source_build._manifest_of(path, there), found)

    def test_a_crate_that_cannot_be_told_counts_as_before(self):
        brings = {"apps/viewer/build.rs": self.BRINGS}
        for more in ({"apps/viewer/Cargo.toml": None}, {"apps/viewer/Cargo.toml": "[package\n"},
                     {"apps/viewer/Cargo.toml": "package = 5\n"}, {"apps/viewer/Cargo.toml": "[package]\nname = [1]\n"},
                     {"apps/viewer/Cargo.toml": "a = " + "[" * 5000},
                     {"Cargo.lock": locked(viewer=[])}, {"Cargo.lock": "version = 4\n[[package]\n"},
                     {"Cargo.lock": "package = [1]\n"}, {"Cargo.lock": locked(larp=["gone"])}):
            with self.subTest(more=str(more)[:60]):
                self.assertFalse(self.both(dict(brings, **more)))
        # Two folders with a crate of a name that the runner needs: which one is meant is not said, or both are.
        other = {"launcher/crates/render/build.rs": self.BRINGS}
        by_path = crate("larp", '\n[target."cfg(windows)".dependencies]\nrender = { path = "..\\\\..\\\\%s" }\n')
        silent = {"Cargo.toml": "[workspace]\n", "apps/larp/Cargo.toml": crate("larp", '\n[dependencies]\nx = "1"\n')}
        self.assertFalse(self.both(dict(other, **silent)))
        self.assertFalse(self.both(dict(other, **{"Cargo.lock": self.PROJECT["Cargo.lock"] + '\n[[package]]\n'
                                                  'name = "render"\nversion = "0.2.0"\n'})))
        for folder, refused in (("Launcher\\\\crates\\\\render", False), ("crates\\\\render", True)):
            with self.subTest(folder=folder):
                self.assertEqual(self.both(dict(other, **dict(silent, **{"apps/larp/Cargo.toml": by_path % folder}))),
                                 refused)
        # The top folder holds a crate of the project itself, which the runner needs.
        self.assertFalse(self.both({"build.rs": self.BRINGS, "Cargo.toml": crate("render", "\n[workspace]\n"),
                                    "apps/larp/Cargo.toml": crate("larp", '\n[dependencies]\nrender.path = "../.."\n'),
                                    "crates/render/Cargo.toml": None, "crates/render/build.rs": None}))

    def test_names_of_libraries_for_the_linker_bring_nothing(self):
        late = 'println!("cargo:rustc-link-arg-bins=/DELAYLOAD:%s.dll"%s);'
        loop = '    for name in %s {\n        %s\n    }\n'
        for listed, line in (('["d3d11", "d3d12", "dwmapi"]', late % ("{name}", "")),
                             ('["d3d12", "dxgi"].iter()', late % ("{}", ", name")),
                             ('&["d3d12"]', 'println!("cargo::rustc-link-lib={name}");\n' + late % ("{name}", ""))):
            with self.subTest(listed=listed):
                self.assertTrue(self.both({"apps/larp/build.rs": BUILD_RS.replace(
                    "}\n", loop % (listed, line) + "}\n")}))
        # A list of folders to copy looks the same, up to what is done with it.
        for line in ('copy(name, out.join(name));', late % ("{name}", "") + ' copy(name, out.join(name));',
                     late % ("{}", ", bring(name)"), 'if name != "dxgi" { copy(name, out.join(name)); }'):
            with self.subTest(line=line):
                self.assertFalse(self.both({"apps/larp/build.rs": BUILD_RS.replace(
                    "}\n", loop % ('["d3d12", "dxgi"]', line) + "}\n")}))
        self.assertFalse(self.both({"apps/larp/build.rs": BUILD_RS.replace("}\n", loop % (
            '["d3d12", "dxgi"]', late % ("{name}", "")) + '    copy("d3d12", out);\n}\n')}))


class ServerBase(ToolsBase):
    def setUp(self):
        super().setUp()
        self.server = fx.FixtureServer().start()
        self.addCleanup(self.server.stop)
        previous = github.configure(self.server.client(cache_dir=os.path.join(self.root, "gh-cache")))
        self.addCleanup(github.configure, previous)
        self.server.add("/%s.git/info/refs?service=git-upload-pack" % REPO, 200,
                        {"Content-Type": "application/x-git-upload-pack-advertisement"},
                        refs_body({"v0.7.6": TAG_COMMIT, "v0.7.5": OTHER_COMMIT}, {"main": MAIN_COMMIT}))
        self.server.add("/%s/releases/latest" % REPO, 302,
                        {"Location": self.server.base + "/%s/releases/tag/v0.7.6" % REPO})
        for commit in (TAG_COMMIT, MAIN_COMMIT, OTHER_COMMIT):
            self.serve_tree(commit, REPO_FILES)

    def serve_tree(self, commit, files):
        shutil.rmtree(os.path.join(self.root, "gh-cache"), True)        # else the tree asked for before is taken
        entries = [{"path": path, "type": "blob", "mode": "100644"} for path in sorted(files)]
        entries.append({"path": "apps", "type": "tree", "mode": "040000"})
        self.server.add("/api/repos/%s/git/trees/%s?recursive=1" % (REPO, commit), 200, {},
                        {"sha": commit, "tree": entries, "truncated": False})
        for path, text in files.items():
            self.server.add("/%s/raw/%s/%s" % (REPO, commit, path), 200, {"Content-Type": "text/plain"},
                            text.encode("utf-8"))

    def plan(self, ref=None):
        return source_build.plan(self.cfg, "https://github.com/%s" % REPO, ref, env=self.env, run_vswhere=False)


class Plans(ServerBase):
    def test_plan_lists_the_exact_commands(self):
        before = time.time()
        plan = self.plan()
        self.assertTrue(before <= plan["made_epoch"] <= time.time(), "a look for updates may end after it")
        self.assertEqual((plan["ref"], plan["ref_kind"], plan["commit"]), ("v0.7.6", "tag", TAG_COMMIT))
        self.assertEqual((plan["package"], plan["bin"], plan["toolchain"]), ("larp", "alder", "1.98.1"))
        self.assertEqual(plan["build_id_env"], "ALDER_BUILD_ID")
        self.assertEqual(plan["runner"], "example-runner")
        self.assertTrue(plan["ready"])
        self.assertRegex(plan["key"], r"^src-%s-[0-9a-f]{6}$" % TAG_COMMIT[:12])
        source = os.path.join(self.lib, "runners", "example-runner", "source")
        git, cargo = (os.path.join(self.tools, name) for name in ("git.exe", "cargo.exe"))
        texts = [step["text"] for step in plan["commands"]]
        self.assertEqual([text.lower() for text in texts], [text.lower() for text in [
            subprocess.list2cmdline([git, "clone", "--filter=blob:none", "--no-checkout", "--",
                                     "%s/%s.git" % (self.server.base, REPO), source]),
            subprocess.list2cmdline([git, "-C", source, "checkout", "--force", "--detach", TAG_COMMIT]),
            subprocess.list2cmdline([git, "-C", source, "rev-parse", "HEAD"]),
            subprocess.list2cmdline([cargo, "fetch", "--locked"]),
            subprocess.list2cmdline([cargo, "build", "--release", "--locked", "--offline", "-p", "larp", "--target",
                                     "x86_64-pc-windows-msvc"])]])
        self.assertEqual(plan["env"]["RUSTFLAGS"], "-C target-cpu=x86-64-v3")
        self.assertEqual(plan["env"]["CARGO_PROFILE_RELEASE_LTO"], "fat")
        self.assertEqual(plan["env"]["CARGO_PROFILE_RELEASE_CODEGEN_UNITS"], "1")
        self.assertEqual(plan["env"]["RUSTUP_AUTO_INSTALL"], "0")
        self.assertEqual(plan["env"]["ALDER_BUILD_ID"], "%s-<yyyyMMddHHmmss>" % TAG_COMMIT[:12])
        self.assertEqual(plan["env"]["CARGO_TARGET_DIR"], os.path.join(self.lib, "runners", "example-runner",
                                                                       "target"))
        self.assertIn("build only projects you trust", plan["notice"])
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")), "a plan downloads and writes nothing")

    def test_missing_toolchain_adds_the_rustup_command(self):
        shutil.rmtree(os.path.join(self.home, ".rustup"))
        plan = self.plan()
        self.assertTrue(plan["ready"])
        self.assertIn([os.path.join(self.tools, "rustup.exe").lower(), "toolchain", "install", "1.98.1", "--profile",
                       "minimal", "--target", "x86_64-pc-windows-msvc"],
                      [[part.lower() for part in step["argv"]] for step in plan["commands"]])
        self.assertEqual([need["name"] for need in plan["needs"]], ["toolchain"])

    def test_refs(self):
        self.assertEqual(self.plan("main")["commit"], MAIN_COMMIT)
        self.assertEqual(self.plan("v0.7.5")["commit"], OTHER_COMMIT)
        self.assertEqual(self.plan()["ref_kind"], "tag", "the newest release, when nothing is asked for")
        plan = self.plan("HEAD")                    # "default branch (newest commit)" of the dialog
        self.assertEqual((plan["ref"], plan["ref_kind"], plan["commit"]), ("main", "branch", MAIN_COMMIT))
        plan = self.plan(MAIN_COMMIT[:10])
        self.assertEqual((plan["ref_kind"], plan["commit"]), ("commit", MAIN_COMMIT))
        self.assertEqual(self.plan(OTHER_COMMIT.upper())["commit"], OTHER_COMMIT)
        with self.assertRaises(library.Refused):
            self.plan("no-such-branch")
        with self.assertRaises(library.Refused):
            self.plan("abcdef1")

    def test_default_branch_when_there_is_no_release(self):
        self.server.add("/%s/releases/latest" % REPO, 302, {"Location": self.server.base + "/%s/releases" % REPO})
        plan = self.plan()
        self.assertEqual((plan["ref"], plan["ref_kind"], plan["commit"]), ("main", "branch", MAIN_COMMIT))

    def test_files_unreadable_before_the_clone(self):
        self.server.add("/api/repos/%s/git/trees/%s?recursive=1" % (REPO, TAG_COMMIT), 500, {}, b"{}")
        plan = self.plan()
        self.assertIsNone(plan["package"])
        self.assertIn("-p <package>", plan["commands"][-1]["text"])
        self.assertIn("after the clone", plan["warnings"][0])

    def test_not_a_runner(self):
        self.serve_tree(TAG_COMMIT, {path: text for path, text in REPO_FILES.items()
                                     if path != "apps/larp/build.rs"})
        with self.assertRaises(library.Refused) as caught:
            self.plan()
        self.assertIn("not a runner of the family", str(caught.exception))
        self.assertTrue(str(caught.exception).startswith(
            "rbench cannot build this source by itself: it does not look like the source of a runner rbench can "
            "fly. Check that the address is the runner's own repository."), caught.exception)
        self.assertTrue(str(caught.exception).endswith(
            " Details: %s at v0.7.6: no build.rs exports D3D12SDKVersion: this is not a runner of the family" % REPO))

    def test_several_programs_that_could_be_the_runner(self):
        # Live: "<repository> at <tag> cannot be built by rbench: several build.rs export D3D12SDKVersion (...)".
        self.serve_tree(TAG_COMMIT, dict(REPO_FILES, **{
            "apps/other/build.rs": BUILD_RS, "apps/other/Cargo.toml": '[package]\nname = "other"\n',
            "apps/other/src/main.rs": "fn main() {}\n"}))
        with self.assertRaises(library.Refused) as caught:
            self.plan()
        self.assertEqual(str(caught.exception), (
            "rbench cannot build this source by itself: it holds more than one program that could be the runner, "
            "and rbench cannot tell which one is. Add a release instead (Download release), or build it yourself and "
            "pick the program in your build's folder (Pick program). Details: %s at v0.7.6: several build.rs export "
            "D3D12SDKVersion (apps/larp/build.rs, apps/other/build.rs): rbench cannot tell which program is the "
            "runner") % REPO)
        self.assertEqual(caught.exception.code, "refused")

    def test_unknown_repository(self):
        with self.assertRaises(github.NotFound):
            source_build.plan(self.cfg, "example-owner/missing", env=self.env, run_vswhere=False)

    def read(self):
        """The Rust files of the commit that the plan asked for, in order."""
        raw = "/%s/raw/%s/" % (REPO, TAG_COMMIT)
        return [path[len(raw):] for _method, path, _headers in self.server.requests
                if path.startswith(raw) and path.endswith(".rs")]

    def test_a_runtime_rbench_does_not_have_is_refused_before_anything_is_downloaded(self):
        # Live: a project was built for minutes, and then rbench turned the program down for its Direct3D 12 version.
        others = {"apps/larp/src/%s.rs" % name: "fn x() {}\n" for name in ("audio", "zone")}
        files = dict(with_files(agility="use parts::SDK;\n" + EXPORT % "SDK", parts="pub const SDK: u32 = 640;\n"),
                     **others)
        self.serve_tree(TAG_COMMIT, files)
        with self.assertRaises(library.Refused) as caught:
            self.plan()
        self.assertEqual(str(caught.exception), (
            "rbench does not build this source, because it could not use the program: %s. Details: %s at v0.7.6: "
            "D3D12SDKVersion is 640 in %s") % (NO_RUNTIME, REPO, AGILITY))
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")))
        # A runtime that rbench has: no more is read than the file that says so.
        self.serve_tree(TAG_COMMIT, dict(files, **{AGILITY: EXPORT % 620}))
        del self.server.requests[:]
        self.assertTrue(self.plan()["commit"])
        self.assertEqual(self.read(), ["apps/larp/build.rs", "desktop/src-tauri/build.rs", AGILITY])

    def test_a_plan_that_is_not_sure_of_the_runtime_leaves_it_to_the_checkout(self):
        newer = with_files(agility=EXPORT % NEWER)
        for more in ({"vendor/D3D12/D3D12Core.dll": "MZ"},                      # the project brings it, it seems
                     {"apps/larp/build/copy.rs": 'const FILE: &str = "D3D12Core.dll";'},
                     {"apps/larp/build.rs": BUILD_RS + "use build_support::bring;",
                      "crates/build-support/src/lib.rs": 'pub fn bring() { copy("D3D12Core.dll"); }'},
                     {AGILITY: 'const LINE: &str = "pub static D3D12SDKVersion: u32 = {};";'},    # it has no number
                     {"apps/larp/src/main.rs": EXPORT % 620},                   # which of the two is not known
                     {"tools/%d.rs" % index: "fn main() {}" for index in range(40)}):       # too many to read
            with self.subTest(more=sorted(more)[:2]):
                self.serve_tree(TAG_COMMIT, dict(newer, **more))
                self.assertEqual(self.plan()["package"], "larp")
        # A file that cannot be read: the plan is made of the others, as before.
        self.serve_tree(TAG_COMMIT, newer)
        self.server.add("/%s/raw/%s/%s" % (REPO, TAG_COMMIT, AGILITY), 500, {}, b"")
        plan = self.plan()
        self.assertEqual((plan["package"], plan["warnings"]), ("larp", []))


class OtherSites(ToolsBase):
    """A plan for a repository on a site that runs Forgejo or Gitea."""

    THERE = "%s/%s" % (ff.SITE, REPO)

    def setUp(self):
        super().setUp()
        self.sites = ff.Sites().use(self)
        self.sites.publish(ff.SITE, REPO, [ff.release("v0.7.6")])
        self.sites.refs(ff.SITE, REPO, refs_body({"v0.7.6": TAG_COMMIT}, {"main": MAIN_COMMIT}))
        self.sites.tree(ff.SITE, REPO, TAG_COMMIT, REPO_FILES, page=4)
        self.sites.asked.clear()

    def plan(self):
        return source_build.plan(self.cfg, "https://" + self.THERE, env=self.env, run_vswhere=False)

    def test_the_plan_names_the_site_and_git_stays_on_it(self):
        plan = self.plan()
        self.assertEqual((plan["repo"], plan["ref"], plan["commit"], plan["package"], plan["build_id_env"]),
                         (self.THERE, "v0.7.6", TAG_COMMIT, "larp", "ALDER_BUILD_ID"))
        self.assertEqual((plan["clone_url"], plan["runner"]), ("https://%s.git" % self.THERE, "example-runner"))
        git = [step["argv"][1:] for step in plan["commands"] if step["step"] in ("clone", "checkout", "verify")]
        self.assertEqual([argv[:3] for argv in git], [
            ["-c", "http.followRedirects=false", "clone"], ["-c", "http.followRedirects=false", "-C"],
            ["-c", "http.followRedirects=false", "-C"]])
        self.assertEqual(git[0][-2], plan["clone_url"])
        again = source_build.commands(dict(plan, checkout_exists=True))[0]
        self.assertEqual((again["step"], again["argv"][1:3]), ("fetch", ["-c", "http.followRedirects=false"]))
        self.assertIn("rbench does not check who is behind forge.example.org. git downloads from forge.example.org,",
                      plan["notice"])
        self.assertEqual(set(self.sites.hosts()), {ff.SITE})
        api = "%s/api/v1/repos/%s" % (ff.SITE, REPO)
        self.assertTrue(all(path.startswith((api, "%s.git/info/refs" % self.THERE)) or path.endswith("/version")
                            for path in self.sites.paths()), "none of its web pages: %s" % self.sites.paths())

    def test_a_build_from_there_is_a_runner_of_that_repository(self):
        self.commit, plan = TAG_COMMIT, self.plan()
        ready = dict(source_build.preflight(self.cfg, plan["toolchain"], self.env, False), ok=True, needs=[],
                     toolchain_installed=True)
        replay = Replay(self)
        with mock.patch.object(source_build, "preflight", return_value=ready), \
                mock.patch.object(source_build, "toolchain_installed", return_value=True):
            result = source_build.build(self.cfg, plan, execute=replay, env=self.env, run_vswhere=False)
        self.assertEqual([step for step, *_rest in replay.calls],
                         ["clone", "checkout", "verify", "fetch-crates", "build"])
        self.assertEqual(replay.calls[0][1][-2], "https://%s.git" % self.THERE)
        runner = library.get_runner(self.cfg, result["runner"])
        self.assertEqual((runner["display_name"], runner["source"]["repo"], result["added"]),
                         ("example-runner", self.THERE, True))
        self.assertIsNone(library.check_updates(self.cfg, result["runner"])[0]["available"])

    def test_a_project_with_a_new_name_is_planned_only_under_that(self):
        old = "example-owner/old-name"
        for url in list(self.sites.routes):             # the site sends every request for the old name on
            if REPO in url:
                self.sites.add(url.replace(REPO, old), 307, {"Location": url})
        with self.assertRaises(github.ApiError) as caught:
            source_build.plan(self.cfg, "%s/%s" % (ff.SITE, old), env=self.env, run_vswhere=False)
        self.assertEqual(str(caught.exception), "this project has another name on forge.example.org now, and git does "
                         "not find it under the old one. Its address is https://" + self.THERE)

    def test_git_lfs_fetches_nothing_and_what_it_left_out_ends_the_build(self):
        plan = self.plan()
        self.assertEqual(source_build.build_env(self.cfg, plan, self.env)["GIT_LFS_SKIP_SMUDGE"], "1")
        self.assertNotIn("GIT_LFS_SKIP_SMUDGE", source_build.build_env(self.cfg, dict(plan, repo=REPO), self.env))
        pointer = "version https://git-lfs.github.com/spec/v1\noid sha256:%s\nsize 5\n" % ("a" * 64)
        self.commit, replay = TAG_COMMIT, Replay(self)
        ready = dict(source_build.preflight(self.cfg, plan["toolchain"], self.env, False), ok=True, needs=[])
        with mock.patch.dict(REPO_FILES, {"shaders/big.bin": pointer}), self.assertRaises(
                source_build.SourceBuildError) as caught, \
                mock.patch.object(source_build, "preflight", return_value=ready):
            source_build.build(self.cfg, plan, execute=replay, env=self.env, run_vswhere=False)
        self.assertTrue(str(caught.exception).startswith(
            "This project keeps files in Git LFS, a separate store for large files (shaders/big.bin is one), and "
            "rbench does not fetch those from forge.example.org. Add a release instead"), caught.exception)
        self.assertEqual([step for step, *_rest in replay.calls], ["clone", "checkout", "verify"])

    def test_a_plan_from_the_page_is_checked_as_ever(self):
        checked = source_build.checked_plan(dict(self.plan(), clone_url="https://%s/x/y.git" % ff.HUB))
        self.assertEqual((checked["repo"], checked["clone_url"]), (self.THERE, "https://%s.git" % self.THERE))

    def test_a_site_of_another_kind_is_refused(self):
        self.sites.add("https://%s/api/v1/version" % ff.SITE, 200, {}, b"<html>")
        with self.assertRaises(forge.NotForge):
            self.plan()

    def test_what_git_says_is_told_of_the_site(self):
        for repo, site in ((self.THERE, "forge.example.org"), (REPO, "GitHub")):
            kind, text = source_build.explain_failure("clone", "fatal: could not read Username for 'https://x': "
                                                      "terminal prompts disabled", 128, {"repo": repo})
            self.assertEqual((kind, text), ("repo-missing", "%s says the repository does not exist or is private, so "
                                            "its source could not be downloaded." % site))
        for status, says in ((301, "forge.example.org sends git to another address, and rbench does not let git "
                                   "follow. If the project has a new address, build it from there."),
                             (429, "forge.example.org sends git nothing for now (429): it was asked too often. Try "
                                   "again later.")):
            self.assertEqual(source_build.explain_failure(
                "clone", "fatal: unable to access 'https://%s.git/': The requested URL returned error: %d"
                % (self.THERE, status), 128, {"repo": self.THERE})[1], says)


class Replay:
    """Stands in for the command runner: recognises each step by its arguments, does what the real tool would leave
    behind (a checkout, a program carrying the build id from the environment) and replays a constructed output."""

    def __init__(self, test, fail=None, build_id=None, cancel_at=None, cancel=None):
        self.test = test
        self.fail = fail or {}
        self.build_id = build_id
        self.cancel_at = cancel_at
        self.cancel = cancel
        self.calls = []
        self.during = {}

    @staticmethod
    def step_of(argv):
        if argv[1] == "-c":                             # a setting of git, for another site than GitHub
            argv = argv[:1] + argv[3:]
        if argv[1] == "clone":
            return "clone"
        if argv[1] == "-C":
            return {"fetch": "fetch", "checkout": "checkout", "rev-parse": "verify"}[argv[3]]
        if argv[1] == "toolchain":
            return "toolchain"
        return {"fetch": "fetch-crates", "build": "build"}[argv[1]]

    def __call__(self, argv, cwd, env, on_line, cancel):
        step = self.step_of(argv)
        self.calls.append((step, list(argv), cwd, dict(env)))
        self.during[step] = {"running": source_build.running(self.test.cfg)}
        if step == self.cancel_at:
            on_line("constructed output before the cancel")
            self.cancel.set()
            fetch.check_cancel(cancel)
        if step in self.fail:
            name, code = self.fail[step]
            for line in fixture_lines(name):
                on_line(line)
            return code
        if step == "clone":
            for path, text in REPO_FILES.items():
                pe_builder.write_file(os.path.join(argv[-1], *path.split("/")), text)
            os.makedirs(os.path.join(argv[-1], ".git"), exist_ok=True)
            lines = fixture_lines("git-clone-ok.txt")
        elif step == "verify":
            lines = [self.test.commit]
        elif step == "build":
            value = self.build_id or env["ALDER_BUILD_ID"]
            target = os.path.join(env["CARGO_TARGET_DIR"], "x86_64-pc-windows-msvc", "release")
            pe_builder.write_file(os.path.join(target, "alder.exe"), pe_builder.runner_pe(
                "LARP", ("LIMITALDER-BUILD-ID:%s;" % value).encode("ascii"), extra=[b"nvprofile"]))
            pe_builder.write_file(os.path.join(cwd, "target", "shader-replace", "built.bin"), b"constructed shader")
            pe_builder.write_file(os.path.join(cwd, "target", "shader-replace", "nvidia-od", "od.bin"), b"od")
            lines = fixture_lines("cargo-build-ok.txt")
        else:
            lines = []
        for line in lines:
            on_line(line)
        return 0


class Builds(ServerBase):
    def setUp(self):
        super().setUp()
        self.commit = TAG_COMMIT
        self.plan_ = self.plan()

    def run_build(self, replay, progress=None, cancel=None):
        return source_build.build(self.cfg, self.plan_, progress=progress, cancel=cancel, execute=replay,
                                  env=self.env, run_vswhere=False)

    def runner_folder(self):
        return os.path.join(self.lib, "runners", "example-runner")

    def assert_nothing_added(self):
        folder = self.runner_folder()
        self.assertFalse(os.path.isdir(os.path.join(folder, "builds")) and os.listdir(os.path.join(folder, "builds")))
        self.assertFalse(os.path.isfile(os.path.join(folder, "runner.json")))
        self.assertFalse(os.path.isfile(os.path.join(folder, "build.lock")))
        self.assertEqual(source_build.running(self.cfg), set())
        staging = library.staging_dir(self.cfg)
        self.assertFalse(os.path.isdir(staging) and os.listdir(staging))
        self.assertEqual(library.list_runners(self.cfg), [])

    def test_a_replayed_build_is_added(self):
        events = []
        replay = Replay(self)
        result = self.run_build(replay, progress=lambda **fields: events.append(fields))
        self.assertEqual(result["runner"], "example-runner")
        self.assertEqual(result["build"], self.plan_["key"])
        self.assertTrue(result["added"])
        self.assertEqual([call[0] for call in replay.calls], ["clone", "checkout", "verify", "fetch-crates", "build"])
        self.assertEqual([call[1] for call in replay.calls], [step["argv"] for step in self.plan_["commands"]])
        env = replay.calls[-1][3]
        self.assertEqual(env["CARGO_TARGET_DIR"], os.path.join(self.runner_folder(), "target"))
        self.assertEqual(env["RUSTFLAGS"], "-C target-cpu=x86-64-v3")
        self.assertEqual(env["CARGO_PROFILE_RELEASE_LTO"], "fat")
        self.assertEqual(env["CARGO_PROFILE_RELEASE_CODEGEN_UNITS"], "1")
        self.assertEqual(env["RUSTUP_AUTO_INSTALL"], "0")
        self.assertIn("10.0.26100.0", env["DXC"])
        self.assertRegex(env["ALDER_BUILD_ID"], r"^%s-\d{14}$" % TAG_COMMIT[:12])
        for name in ("LARP_DATA_DIR", "BIRCH_CACHE_DIR", "OTHER_BUILD_ID"):
            self.assertNotIn(name, env)
        build = library.get_build(self.cfg, "example-runner", result["build"])
        source = build["source"]
        self.assertEqual(source["kind"], "source")
        self.assertEqual((source["repo"], source["ref"], source["commit"]), (REPO, "v0.7.6", TAG_COMMIT))
        self.assertEqual((source["toolchain"], source["package"], source["bin"]), ("1.98.1", "larp", "alder"))
        self.assertEqual(source["flags"], source_build.FLAGS)
        self.assertEqual(source["build_id"], env["ALDER_BUILD_ID"])
        self.assertEqual(source["compiled"], 6)
        # The tools that made it (design note 6.5), by version only: no path of this PC enters the record.
        self.assertEqual((source["msvc"], source["windows_sdk"]), ("14.44.35207", "10.0.26100.0"))
        self.assertIsInstance(source["duration_s"], float)
        self.assertEqual(source["log"], "logs/" + os.path.basename(result["log"]))
        self.assertNotIn(self.root.lower(), json.dumps(build).lower().replace("\\\\", "\\"))
        self.assertEqual(build["label"], "v0.7.6@%s (built here)" % TAG_COMMIT[:7])
        self.assertEqual(build["exe"]["build_id"], "ALDER:%s" % env["ALDER_BUILD_ID"])
        self.assertEqual(sorted(os.listdir(library.payload_dir(self.cfg, "example-runner", result["build"]))),
                         ["alder.exe", "shader-replace"])
        runner = library.get_runner(self.cfg, "example-runner")
        self.assertEqual(runner["source"]["kind"], "github-source")
        self.assertEqual(runner["source"]["repo"], REPO)
        self.assertEqual(runner["profile"], "larp-generic")
        self.assertFalse(os.path.isfile(os.path.join(self.runner_folder(), "pending.json")))
        self.assertFalse(os.path.isfile(os.path.join(self.runner_folder(), "build.lock")))
        compiled = [event["compiled"] for event in events if "compiled" in event]
        self.assertEqual(compiled, [1, 2, 3, 4, 5, 6])
        self.assertTrue(all(event["total"] == 6 for event in events if "compiled" in event))
        with open(result["log"], encoding="utf-8") as handle:
            log = handle.read()
        self.assertIn("> ", log)
        self.assertIn("Finished `release` profile", log)
        self.assertIn("added build %s" % result["build"], log)
        self.assertEqual(replay.during["build"]["running"], {"example-runner"})
        # The same plan again: the build exists, nothing runs.
        again = Replay(self)
        self.assertFalse(self.run_build(again)["added"])
        self.assertEqual(again.calls, [])

    def test_a_second_build_reuses_the_checkout_and_the_target(self):
        self.run_build(Replay(self))
        self.commit = MAIN_COMMIT
        self.plan_ = self.plan("main")
        self.assertTrue(self.plan_["runner_exists"])
        self.assertEqual(self.plan_["commands"][0]["argv"][2:4], [os.path.join(self.runner_folder(), "source"),
                                                                 "fetch"])
        replay = Replay(self)
        result = self.run_build(replay)
        self.assertEqual([call[0] for call in replay.calls], ["fetch", "checkout", "verify", "fetch-crates", "build"])
        self.assertEqual(result["runner"], "example-runner")
        self.assertEqual(library.default_build(self.cfg, "example-runner"), result["build"])
        self.assertEqual(len(library.list_builds(self.cfg, "example-runner")), 2)

    def test_failures_in_plain_words_keep_the_log_and_add_nothing(self):
        steps = {"git-repo-not-found.txt": "clone", "git-no-network.txt": "clone", "git-bad-commit.txt": "checkout",
                 "rustup-toolchain-missing.txt": "fetch-crates", "cargo-fetch-network.txt": "fetch-crates"}
        for name, kind in sorted(EXPECTED_KINDS.items()):
            step = steps.get(name, "build")
            # Each attempt starts without a checkout, so that the first git step is the clone.
            shutil.rmtree(os.path.join(self.runner_folder(), "source"), ignore_errors=True)
            with self.subTest(fixture=name):
                with self.assertRaises(source_build.SourceBuildError) as caught:
                    self.run_build(Replay(self, fail={step: (name, 101)}))
                error = caught.exception
                self.assertEqual(error.kind, kind)
                self.assertEqual(error.step, step)
                self.assertIn(PLAIN_WORDS[kind], str(error))
                self.assertTrue(os.path.isfile(error.log))
                self.assertTrue(error.tail)
                self.assertEqual(error.code, "refused")
                self.assert_nothing_added()
        logs = os.listdir(os.path.join(self.runner_folder(), "logs"))
        self.assertGreaterEqual(len(logs), 1)

    def test_rebuild_available(self):
        self.run_build(Replay(self))
        found = library.check_updates(self.cfg, "example-runner")
        self.assertEqual(found, [{"runner": "example-runner", "kind": "rebuild", "current": "v0.7.6@%s"
                                  % TAG_COMMIT[:7], "available": None}])
        newer = hashlib.sha1(b"constructed example-runner v0.7.7").hexdigest()
        self.server.add("/%s.git/info/refs?service=git-upload-pack" % REPO, 200,
                        {"Content-Type": "application/x-git-upload-pack-advertisement"},
                        refs_body({"v0.7.6": TAG_COMMIT, "v0.7.7": newer}, {"main": MAIN_COMMIT}))
        self.server.add("/%s/releases/latest" % REPO, 302,
                        {"Location": self.server.base + "/%s/releases/tag/v0.7.7" % REPO})
        self.assertEqual(library.check_updates(self.cfg, "example-runner")[0]["available"], "v0.7.7")
        self.assertEqual(library.get_runner(self.cfg, "example-runner")["update"]["kind"], "rebuild")
        self.commit = newer
        self.plan_ = self.plan("v0.7.7")
        self.run_build(Replay(self))
        self.assertIsNone(library.get_runner(self.cfg, "example-runner")["update"]["available"], "it is there now")

    def test_rebuild_of_a_branch_follows_its_head(self):
        self.commit = MAIN_COMMIT
        self.plan_ = self.plan("main")
        self.run_build(Replay(self))
        self.assertIsNone(library.check_updates(self.cfg, "example-runner")[0]["available"])
        moved = hashlib.sha1(b"constructed example-runner main moved").hexdigest()
        self.server.add("/%s.git/info/refs?service=git-upload-pack" % REPO, 200,
                        {"Content-Type": "application/x-git-upload-pack-advertisement"},
                        refs_body({"v0.7.6": TAG_COMMIT}, {"main": moved}))
        self.assertEqual(library.check_updates(self.cfg, "example-runner")[0]["available"], "main@%s" % moved[:7])
        self.commit = moved
        self.plan_ = self.plan("main")
        self.run_build(Replay(self))
        self.assertIsNone(library.get_runner(self.cfg, "example-runner")["update"]["available"], "it is there now")

    def test_an_unknown_failure(self):
        with self.assertRaises(source_build.SourceBuildError) as caught:
            self.run_build(Replay(self, fail={"build": ("git-clone-ok.txt", 3)}))
        self.assertEqual(caught.exception.kind, "failed")
        self.assertIn("exit code 3", str(caught.exception))

    def test_a_program_without_the_build_id_is_refused(self):
        with self.assertRaises(source_build.SourceBuildError) as caught:
            self.run_build(Replay(self, build_id="somewhere-else"))
        self.assertEqual(caught.exception.kind, "build-id")
        self.assert_nothing_added()

    def test_a_checkout_at_another_commit_is_refused(self):
        self.commit = OTHER_COMMIT
        with self.assertRaises(source_build.SourceBuildError) as caught:
            self.run_build(Replay(self))
        self.assertEqual(caught.exception.kind, "commit-mismatch")
        self.assert_nothing_added()

    def test_cancel_during_the_build_leaves_nothing_in_builds(self):
        for step in ("clone", "fetch-crates", "build"):
            with self.subTest(step=step):
                cancel = threading.Event()
                with self.assertRaises(fetch.Cancelled):
                    self.run_build(Replay(self, cancel_at=step, cancel=cancel), cancel=cancel)
                self.assert_nothing_added()
        logs = os.path.join(self.runner_folder(), "logs")
        texts = []
        for name in os.listdir(logs):
            with open(os.path.join(logs, name), encoding="utf-8") as handle:
                texts.append(handle.read())
        self.assertTrue(any("cancelled by the user" in text for text in texts))

    def test_missing_tools_refuse_before_anything_runs(self):
        os.remove(os.path.join(self.tools, "git.exe"))
        replay = Replay(self)
        with self.assertRaises(source_build.NotReady) as caught:
            self.run_build(replay)
        self.assertEqual(replay.calls, [])
        self.assertIn("winget install Git.Git", str(caught.exception))
        self.assertEqual([need["name"] for need in caught.exception.needs], ["git"])

    def test_busy_while_a_run_is_live_and_other_actions_wait_for_the_build(self):
        with mock.patch.object(library, "run_live", return_value=True):
            with self.assertRaises(library.Busy):
                self.run_build(Replay(self))
        seen = {}

        class Checking(Replay):
            def __call__(inner, argv, cwd, env, on_line, cancel):
                if inner.step_of(argv) == "build":
                    for name, action in (("remove", lambda: library.remove_runner(self.cfg, "example-runner")),
                                         ("move", lambda: library.move_data(self.cfg, "library",
                                                                            os.path.join(self.root, "moved"))),
                                         ("again", lambda: source_build.build(self.cfg, self.plan_, execute=Replay(
                                             self), env=self.env, run_vswhere=False))):
                        try:
                            action()
                            seen[name] = "done"
                        except library.LibraryError as error:
                            seen[name] = error.code
                return super().__call__(argv, cwd, env, on_line, cancel)

        self.run_build(Checking(self))
        self.assertEqual(seen, {"remove": "busy", "move": "busy", "again": "busy"})

    def test_a_build_lock_of_another_live_process_counts(self):
        folder = self.runner_folder()
        os.makedirs(folder)
        child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        library.write_json(os.path.join(folder, "build.lock"), {"pid": child.pid})
        self.assertEqual(source_build.running(self.cfg), {"example-runner"})
        child.kill()
        child.wait()
        self.assertEqual(source_build.running(self.cfg), set())


class Leaving(Replay):
    """A replay that leaves something else behind than a build that can be added: a second program that could be
    the runner in the checkout ("two"), no program ("nothing"), a runner that delay-loads its controller file
    ("late"), a program that is no runner ("other"), a source that says that its program will ask for a runtime rbench
    does not have ("asks"), or such a program, alone ("newer") or with the runtime beside it ("brings"). sdk: the
    version of that runtime; with one that rbench can download the last three can be added."""

    def __init__(self, test, what, sdk=NEWER, **options):
        super().__init__(test, **options)
        self.what, self.sdk = what, sdk

    def __call__(self, argv, cwd, env, on_line, cancel):
        code = super().__call__(argv, cwd, env, on_line, cancel)
        step = self.step_of(argv)
        program = os.path.join(env["CARGO_TARGET_DIR"], "x86_64-pc-windows-msvc", "release", "alder.exe")
        if step == "clone" and self.what == "two":
            for name, text in (("build.rs", BUILD_RS), ("Cargo.toml", '[package]\nname = "other"\n'),
                               ("src/main.rs", "fn main() {}\n")):
                pe_builder.write_file(os.path.join(argv[-1], "apps", "other", *name.split("/")), text)
        elif step == "clone" and self.what == "asks":
            pe_builder.write_file(os.path.join(argv[-1], *AGILITY.split("/")), EXPORT % self.sdk)
        elif step == "build" and (self.what in ("newer", "brings") or self.sdk != NEWER):
            pe_builder.write_file(program, pe_builder.runner_pe("LARP", (
                "LIMITALDER-BUILD-ID:%s;" % env["ALDER_BUILD_ID"]).encode("ascii"), sdk_version=self.sdk))
            if self.what == "brings":
                pe_builder.write_file(os.path.join(os.path.dirname(program), "D3D12", "D3D12Core.dll"),
                                      pe_builder.d3d12_core_pe(self.sdk))
        elif step == "build" and self.what == "nothing":
            os.remove(program)
        elif step == "build" and self.what == "late":
            pe_builder.write_file(program, pe_builder.runner_pe(
                "LARP", ("LIMITALDER-BUILD-ID:%s;" % env["ALDER_BUILD_ID"]).encode("ascii"), xinput=False,
                delay_xinput=True))
        elif step == "build" and self.what == "other":
            pe_builder.write_file(program, pe_builder.build_pe(imports=["kernel32.dll"]))
        return code


class Replayed(ServerBase):
    """The tools are taken as found (Preflight has their tests), so that these builds are replayed on every system."""

    def setUp(self):
        super().setUp()
        self.commit = TAG_COMMIT
        self.plan_ = self.plan()
        tools = {name: os.path.join(self.tools, name + ".exe") for name in ("git", "rustup", "cargo", "dxc", "link")}
        patcher = mock.patch.object(source_build, "preflight", return_value={
            "ok": True, "items": [], "needs": [], "tools": tools, "toolchain_installed": True, "free_bytes": None,
            "msvc_version": "14.44.35207", "sdk_version": "10.0.26100.0"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def replay(self, replay, **more):
        return source_build.build(self.cfg, self.plan_, execute=replay, env=self.env, run_vswhere=False, **more)


class BuildRefusals(Replayed):
    """A build whose result cannot be added says so as the other ways of adding a runner do: what is the case, what
    to do, then the technical reasons."""

    INSTEAD = ("Add a release instead (Download release), or build it yourself and pick the program in your build's "
               "folder (Pick program).")

    def refused(self, what):
        with self.assertRaises(source_build.SourceBuildError) as caught:
            source_build.build(self.cfg, self.plan_, execute=Leaving(self, what), env=self.env, run_vswhere=False)
        folder = os.path.join(self.lib, "runners", "example-runner")
        self.assertFalse(os.path.isdir(os.path.join(folder, "builds")) and os.listdir(os.path.join(folder, "builds")))
        self.assertFalse(os.path.isfile(os.path.join(folder, "runner.json")))
        self.assertEqual(source_build.running(self.cfg), set())
        self.assertEqual(caught.exception.code, "refused")
        with open(caught.exception.log, encoding="utf-8") as handle:
            return str(caught.exception), caught.exception.kind, handle.read()

    def test_a_checkout_with_two_programs_that_could_be_the_runner(self):
        text, kind, log = self.refused("two")
        self.assertEqual(kind, "not-a-runner")
        self.assertEqual(text, (
            "rbench cannot build this source by itself: it holds more than one program that could be the runner, "
            "and rbench cannot tell which one is. %s Details: %s at v0.7.6: several build.rs export D3D12SDKVersion "
            "(apps/larp/build.rs, apps/other/build.rs): rbench cannot tell which program is the runner")
            % (self.INSTEAD, REPO))
        self.assertIn("failed: %s" % text, log)

    def test_a_build_that_leaves_no_program(self):
        text, kind, _log = self.refused("nothing")
        self.assertEqual(kind, "no-program")
        plain, details = text.split(" Details: ")
        self.assertEqual(plain, "The build ran to its end, but rbench did not find the program it should have made. "
                         + self.INSTEAD)
        self.assertTrue(details.startswith("cargo finished, but alder.exe is not where it should be ("), details)

    def test_a_built_runner_that_loads_its_controller_file_too_late(self):
        # The same words as for a picked program and for a release (inspect_exe.refusal_words).
        text, kind, log = self.refused("late")
        self.assertEqual(kind, "not-a-runner")
        plain, details = text.split(" Details: ")
        self.assertEqual(plain, "%s %s" % (inspect_exe.LATE, inspect_exe.TIMED_RUN))
        self.assertTrue(details.startswith("the program built is not a runner rbench can fly: xinput1_4.dll is not a "
                                           "static import (only delay-loaded"), details)
        self.assertIn("failed: not a runner rbench can fly: xinput1_4.dll is not a static import", log)

    def test_a_built_program_that_is_no_runner(self):
        # One program was built: the words are those for a picked program, not those for a release's zip.
        text, kind, _log = self.refused("other")
        self.assertEqual(kind, "not-a-runner")
        plain, details = text.split(" Details: ")
        self.assertEqual(plain, "This program is not a runner of a kind rbench can fly. %s" % inspect_exe.OWN_PROGRAM)
        self.assertTrue(plain.endswith("or add the release's main Windows zip (Download release)."), plain)
        self.assertTrue(details.startswith("the program built is not a runner rbench can fly: no D3D12SDKVersion "
                                           "export"), details)

    def test_a_checkout_that_asks_for_a_runtime_rbench_does_not_have_is_not_built(self):
        # The plan did not know it (its files could not be read, say): nothing is built for minutes in vain.
        replay = Leaving(self, "asks")
        with self.assertRaises(source_build.SourceBuildError) as caught:
            self.replay(replay)
        self.assertEqual([step for step, *_rest in replay.calls], ["clone", "checkout", "verify"])
        self.assertEqual((caught.exception.kind, str(caught.exception)), ("runtime", (
            "rbench does not build this source, because it could not use the program: %s. Details: %s at v0.7.6: "
            "D3D12SDKVersion is 640 in %s") % (NO_RUNTIME, REPO, AGILITY)))
        with open(caught.exception.log, encoding="utf-8") as handle:
            self.assertIn("failed: %s" % caught.exception, handle.read())

    def test_a_built_program_that_asks_for_a_runtime_rbench_does_not_have(self):
        text, kind, _log = self.refused("newer")
        self.assertEqual((kind, text), ("payload", "The program built cannot be used: %s." % NO_RUNTIME))

    def test_a_build_that_puts_the_runtime_beside_its_program_is_added(self):
        bring = BUILD_RS.replace("}\n", '    copy("D3D12Core.dll", out);\n}\n')
        with mock.patch.dict(REPO_FILES, {AGILITY: EXPORT % NEWER, "apps/larp/build.rs": bring}):
            result = self.replay(Leaving(self, "brings"))
        build = library.get_build(self.cfg, result["runner"], result["build"])
        self.assertEqual((build["exe"]["d3d12_sdk_version"], build["runtimes"]["d3d12"]), (NEWER, "payload"))

    def test_a_checkout_that_holds_the_runtime_is_built(self):
        with mock.patch.dict(REPO_FILES, {AGILITY: EXPORT % NEWER, "vendor/x64/D3D12Core.dll": "MZ"}):
            self.assertTrue(self.replay(Leaving(self, "brings"))["added"])


class FurtherRuntime(Replayed):
    """A source whose program will ask for another version of the Direct3D 12 runtime than the setup's, one that rbench
    can download: the plan says so, and rbench fetches it before cargo runs."""

    WORDS = "version 1.621.0 ("

    def setUp(self):
        super().setUp()
        self.nuget, self.files = fx.serve_runtime(self, self.root, pe_builder.d3d12_core_pe(621))

    def notice_of(self, more=(), **named):
        self.serve_tree(TAG_COMMIT, dict(with_files(**named), **dict(more)))
        plan = self.plan()
        self.assertEqual(plan["notice"], source_build.notice(REPO, plan["runtime"]))
        self.assertEqual(bool(plan["runtime"]), "api.nuget.org" in plan["notice"])
        return plan["runtime"] and plan["runtime"].split(self.WORDS)[0]

    def test_the_plans_notice_names_the_download(self):
        needs = "The program needs version 621 of Microsoft's Direct3D 12 runtime"
        self.assertEqual(self.notice_of(agility=EXPORT % 621),
                         needs + " and does not bring it. rbench downloads it too: ")
        script = {"apps/larp/build/copy.rs": 'const FILE: &str = "D3D12Core.dll";'}
        self.assertEqual(self.notice_of(more=script, agility=EXPORT % 621),
                         needs + ". If it does not bring it, rbench downloads it too: ")
        self.assertEqual(self.notice_of(), "If the program needs another version of Microsoft's Direct3D 12 runtime "
                         "than the setup's and does not bring it, rbench downloads it too: ", "nothing tells")
        self.assertIsNone(self.notice_of(agility=EXPORT % 620), "the setup has it")
        library.further_runtime(self.cfg, 621)
        self.assertEqual([self.notice_of(agility=EXPORT % 621), self.notice_of()], [None, None], "it is here already")

    def test_the_users_yes_reaches_the_build(self):
        for runtime in (True, False):
            with self.subTest(runtime=runtime), mock.patch.object(library, "_settle"), \
                    mock.patch.object(source_build, "build", return_value={"runner": "alder"}) as build:
                library.add_source(self.cfg, {"repo": REPO, "ref": "v0.7.6"}, runtime=runtime)
                self.assertIs(build.call_args.kwargs["runtime"], runtime)

    def built(self, replay, **options):
        """What a build with the user's yes has added."""
        result = self.replay(replay, runtime=True, **options)
        payload = library.payload_dir(self.cfg, result["runner"], result["build"])
        with open(os.path.join(payload, "D3D12", "D3D12Core.dll"), "rb") as handle:
            self.assertEqual(handle.read(), self.files["D3D12Core.dll"])
        with open(result["log"], encoding="utf-8") as handle:
            return library.get_build(self.cfg, result["runner"], result["build"])["runtimes"], handle.read()

    def test_it_is_fetched_before_cargo_runs(self):
        asked, reported = [], []
        replay = Leaving(self, "asks", sdk=621)

        def execute(argv, *rest):
            asked.append((replay.step_of(argv), len(self.nuget.asked)))
            return replay(argv, *rest)

        runtimes, log = self.built(execute, progress=lambda **fields: reported.append(fields))
        self.assertEqual(asked, [("clone", 0), ("checkout", 0), ("verify", 0), ("fetch-crates", 1), ("build", 1)])
        self.assertEqual((runtimes, len(self.nuget.asked)), ({"d3d12": "payload", "d3d12_version": "1.621.0"}, 1))
        self.assertIn("downloading https://api.nuget.org/", log)
        self.assertTrue(any("downloading https://api.nuget.org/" in fields.get("line", "") for fields in reported))
        self.assertFalse(any("bytes" in fields for fields in reported), "the bar of a build counts crates")

    def test_a_source_that_does_not_tell_is_helped_after_the_build(self):
        self.assertEqual(self.built(Leaving(self, "newer", sdk=621))[0],
                         {"d3d12": "payload", "d3d12_version": "1.621.0"})

    def test_a_source_that_asks_for_the_setups_downloads_nothing(self):
        result = self.replay(Leaving(self, "asks", sdk=620))
        build = library.get_build(self.cfg, result["runner"], result["build"])
        self.assertEqual((build["runtimes"], self.nuget.asked), ({"d3d12": "runtime"}, []))

    def test_a_build_that_brings_it_has_its_own(self):
        bring = BUILD_RS.replace("}\n", '    copy("D3D12Core.dll", out);\n}\n')
        with mock.patch.dict(REPO_FILES, {AGILITY: EXPORT % 621, "apps/larp/build.rs": bring}):
            self.assertEqual(self.built(Leaving(self, "brings", sdk=621))[0], {"d3d12": "payload"})
        self.assertEqual(self.nuget.asked, [])

    def test_a_rebuild_asks_before_cargo_runs(self):
        replay = Leaving(self, "asks", sdk=621)
        with self.assertRaises(library.RuntimeNeeded) as caught:
            self.replay(replay)
        self.assertEqual(caught.exception.question["again"], {"kind": "rebuild", "ref": "v0.7.6"})
        self.assertEqual([step for step, *_rest in replay.calls], ["clone", "checkout", "verify"])
        self.assertEqual((self.nuget.asked, source_build.running(self.cfg)), ([], set()))

    def test_a_download_that_fails_or_is_cancelled_ends_it_before_cargo_runs(self):
        url = next(iter(self.nuget.routes))
        good, cancel = self.nuget.routes[url], threading.Event()
        for answer, error, stop in (((503, {}, b""), library.Refused, None), (good, fetch.Cancelled, cancel)):
            self.nuget.add(url, *answer)
            replay = Leaving(self, "asks", sdk=621)
            with self.subTest(error=error.__name__), self.assertRaises(error):
                self.replay(replay, runtime=True, cancel=stop, progress=lambda line=None, **_more: (
                    stop.set() if stop and "nuget" in str(line) else None))
            self.assertNotIn("fetch-crates", [step for step, *_rest in replay.calls])
            self.assertEqual(library.runner_ids(self.cfg), [])
            self.assertEqual([left["id"] for left in library.source_leftovers(self.cfg)], ["example-runner"])
        folder = os.path.join(self.lib, "runners", "example-runner", "logs")
        texts = []
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                texts.append(handle.read())
        self.assertIn("failed: Nothing was added: the program needs version 621", "".join(texts))
        self.assertTrue("".join(texts).endswith("cancelled by the user\n"))


class Leftovers(Replayed):
    """What a build from source leaves behind when it adds nothing: kept for the next try, but the user sees it and can
    remove it."""

    def setUp(self):
        super().setUp()
        self.bin, self.recycled = os.path.join(self.root, "bin"), []
        self.folder = os.path.join(self.lib, "runners", "example-runner")
        self.meanwhile = lambda: None

        def trash(path):
            self.meanwhile()
            self.recycled.append(os.path.relpath(path, self.folder))
            shutil.move(path, os.path.join(self.bin, str(len(self.recycled))))
            return True

        os.makedirs(self.bin)
        patcher = mock.patch.object(library, "trash", trash)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fails(self):
        with self.assertRaises(source_build.SourceBuildError):
            self.replay(Replay(self, fail={"build": ("cargo-build-compile-error.txt", 101)}))
        pe_builder.write_file(os.path.join(self.folder, "target", "x86_64-pc-windows-msvc", "part.rlib"), b"part")

    def left(self):
        found = library.source_leftovers(self.cfg)
        self.assertTrue(all(item.pop("bytes") > 0 for item in found), found)
        return found

    HERE = {"id": "example-runner", "repo": REPO, "name": "example-runner", "in_library": False}

    def test_a_failed_build_is_listed_until_the_user_removes_it(self):
        self.assertEqual(library.source_leftovers(self.cfg), [])
        self.fails()
        self.assertEqual((library.list_runners(self.cfg), self.left()), ([], [self.HERE]))
        size = sum(os.path.getsize(os.path.join(root, name)) for root, _dirs, names in os.walk(self.folder)
                   for name in names)
        self.assertEqual(library.source_leftovers(self.cfg)[0]["bytes"], size)
        self.plan_ = self.plan()                                    # another try goes on with it
        self.assertEqual((self.plan_["runner"], self.plan_["commands"][0]["step"]), ("example-runner", "fetch"))
        library.remove_leftover(self.cfg, "example-runner")
        self.assertEqual((self.recycled, os.listdir(os.path.join(self.lib, "runners"))), (["."], []))
        self.assertEqual(library.source_leftovers(self.cfg), [])
        self.assertEqual(source_build.running(self.cfg), set())
        with self.assertRaises(library.UnknownRunner):
            library.remove_leftover(self.cfg, "example-runner")
        self.plan_ = self.plan()                                    # and without it from the beginning, to the end
        self.assertEqual((self.plan_["runner"], self.plan_["commands"][0]["step"]), ("example-runner", "clone"))
        self.assertTrue(self.replay(Replay(self))["added"])
        self.assertEqual(library.source_leftovers(self.cfg), [])

    def test_a_cancelled_build_is_listed_and_one_that_runs_is_left_alone(self):
        cancel, seen = threading.Event(), []

        class Looking(Replay):
            def __call__(inner, *args):
                seen.append(library.source_leftovers(self.cfg))
                with self.assertRaises(library.Busy):
                    library.remove_leftover(self.cfg, "example-runner")
                return super().__call__(*args)

        with self.assertRaises(fetch.Cancelled):
            self.replay(Looking(self, cancel_at="build", cancel=cancel), cancel=cancel)
        self.assertEqual((seen, self.recycled), ([[]] * 5, []))
        self.assertEqual(self.left(), [self.HERE])
        # And no build begins while it is being removed, nor does another window remove it.
        busy = []

        def build():
            for action in (lambda: self.replay(Replay(self)),
                           lambda: library.remove_leftover(self.cfg, "example-runner")):
                with self.assertRaises(library.Busy) as caught:
                    action()
                busy.append(str(caught.exception))

        self.meanwhile = build
        library.remove_leftover(self.cfg, "example-runner")
        self.meanwhile = lambda: None
        self.assertEqual(busy, ["a source build of example-runner is already running, or what one left is being "
                                "removed", "Removing what a source build left is not possible while a source build "
                                "runs, or what one left is being removed (example-runner); wait for it to finish, or "
                                "cancel the build"])
        self.fails()
        for module, name, says in ((library, "run_live", True), (source_build, "running", {"example-runner"})):
            with mock.patch.object(module, name, return_value=says), self.assertRaises(library.Busy):
                library.remove_leftover(self.cfg, "example-runner")     # a flight, a build of another rbench

    def test_a_runner_with_a_build_made_here_keeps_its_folders(self):
        self.replay(Replay(self))
        self.commit, self.plan_ = MAIN_COMMIT, self.plan("main")
        with self.assertRaises(source_build.SourceBuildError):
            self.replay(Replay(self, fail={"build": ("cargo-build-compile-error.txt", 101)}))
        self.assertEqual(library.source_leftovers(self.cfg), [])
        with self.assertRaises(library.UnknownRunner):
            library.remove_leftover(self.cfg, "example-runner")
        self.assertEqual(self.recycled, [])

    def test_a_release_added_after_it_keeps_what_is_its_own(self):
        self.fails()
        # The release goes into the same folder (library.add_release takes runner_for_repo's id).
        library.write_json(os.path.join(self.folder, "runner.json"), {
            "id": "example-runner", "display_name": "Alder", "source": {"kind": "github-release", "repo": REPO}})
        os.makedirs(os.path.join(self.folder, "builds", "rel-v0.7.6-0123abcd", "payload"))
        self.assertEqual(self.left(), [dict(self.HERE, in_library=True)])
        library.remove_leftover(self.cfg, "example-runner")
        self.assertEqual(self.recycled, ["source", "target"])
        self.assertEqual(sorted(os.listdir(self.folder)), ["builds", "logs", "pending.json", "runner.json"])
        self.assertEqual(library.source_leftovers(self.cfg), [])

    def test_a_folder_that_is_not_plainly_a_source_builds_is_left_alone(self):
        self.fails()
        shutil.copytree(self.folder, os.path.join(self.lib, "runners", "Not an id"))
        for name in ("builds", "cache", "mine.txt"):                # a runner whose record was lost, the user's file
            path = os.path.join(self.folder, name)
            pe_builder.write_file(os.path.join(path, "x") if "." not in name else path, b"x")
            with self.subTest(name=name):
                self.assertEqual(library.source_leftovers(self.cfg), [])
                with self.assertRaises(library.UnknownRunner):
                    library.remove_leftover(self.cfg, "example-runner")
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        self.assertEqual(len(library.source_leftovers(self.cfg)), 1)
        os.remove(os.path.join(self.folder, "pending.json"))        # nothing says what it is
        self.assertEqual(library.source_leftovers(self.cfg), [])
        for bad in ("..", "Not an id", "", None):
            with self.assertRaises(library.UnknownRunner):
                library.remove_leftover(self.cfg, bad)
        self.assertEqual(self.recycled, [])


class ForgedPlans(ServerBase):
    """POST /api/runners passes the page's plan on as it is: build() runs only rbench's own commands with its own
    flags, whatever the plan says (design 4.1: git only from GitHub, the commands shown are the commands run). The
    commands are replayed, never run."""

    def setUp(self):
        super().setUp()
        self.commit = TAG_COMMIT
        self.plan_ = self.plan()

    def run_build(self, replay):
        return source_build.build(self.cfg, self.plan_, execute=replay, env=self.env, run_vswhere=False)

    def runner_folder(self):
        return os.path.join(self.lib, "runners", "example-runner")

    def forged(self, **fields):
        plan = json.loads(json.dumps(self.plan_))
        plan.update(fields)
        return plan

    def test_clone_address_flags_runner_folders_and_tools_come_from_rbench(self):
        other = os.path.join(self.lib, "runners", "other")
        library.write_json(os.path.join(other, "runner.json"), {
            "schema": library.RUNNER_SCHEMA, "display_name": "other",
            "source": {"kind": "github-release", "repo": "example-owner/other"}})
        self.plan_ = self.forged(
            clone_url="--upload-pack=notepad.exe", runner="other",
            flags={"rustflags": "-C linker=notepad.exe", "lto": "off", "codegen_units": 99},
            tools={"git": "notepad.exe", "cargo": "notepad.exe", "rustup": "notepad.exe"},
            source_dir=os.path.join(self.root, "elsewhere"), target_dir=os.path.join(self.root, "elsewhere-target"),
            dxc="notepad.exe", commands=[{"step": "clone", "argv": ["notepad.exe"]}])
        genuine = self.plan()
        replay = Replay(self)
        result = self.run_build(replay)
        self.assertEqual([call[1] for call in replay.calls], [step["argv"] for step in genuine["commands"]])
        clone = replay.calls[0][1]
        self.assertEqual(clone[1:6], ["clone", "--filter=blob:none", "--no-checkout", "--",
                                      "%s/%s.git" % (self.server.base, REPO)])
        self.assertEqual(clone[6], os.path.join(self.runner_folder(), "source"))
        for _step, argv, cwd, env in replay.calls:
            self.assertFalse(any("notepad" in part.lower() for part in argv), argv)
            self.assertNotIn("notepad", (cwd or "").lower())
            self.assertEqual(env["RUSTFLAGS"], source_build.FLAGS["rustflags"])
            self.assertEqual(env["CARGO_PROFILE_RELEASE_LTO"], "fat")
            self.assertEqual(env["CARGO_PROFILE_RELEASE_CODEGEN_UNITS"], "1")
            self.assertEqual(env["CARGO_TARGET_DIR"], os.path.join(self.runner_folder(), "target"))
            self.assertIn("10.0.26100.0", env["DXC"])
        self.assertEqual(result["runner"], "example-runner")
        self.assertEqual(result["build"], genuine["key"])
        source = library.get_build(self.cfg, "example-runner", result["build"])["source"]
        self.assertEqual(source["flags"], source_build.FLAGS)
        self.assertEqual(library.list_builds(self.cfg, "other"), [])
        self.assertFalse(os.path.exists(os.path.join(self.root, "elsewhere")))

    def test_fields_rbench_never_makes_are_refused_before_anything_runs(self):
        cases = {
            "build_id_env": ["RUSTC_WRAPPER", "GIT_SSH_COMMAND", "x_BUILD_ID", "A_BUILD_ID=1", 7],
            "package": ["--config=build.rustc-wrapper='x'", "larp alder", "-p", ""],
            "bin": ["../alder", "alder.exe /c"],
            "toolchain": ["--force", "1.98.1 extra", "+nightly"],
            "ref": ["v0.7.6 --upload-pack=x", "", "line\nbreak", 5],
            "ref_kind": ["remote"],
            "commit": [TAG_COMMIT[:12], "z" * 40, None],
            "crates": ["six", -1, True],
            "warnings": ["one sentence", [1, 2]],
        }
        for name, values in cases.items():
            for value in values:
                with self.subTest(field=name, value=value):
                    replay = Replay(self)
                    with self.assertRaises(library.LibraryError) as caught:
                        source_build.build(self.cfg, self.forged(**{name: value}), execute=replay, env=self.env,
                                           run_vswhere=False)
                    self.assertIn("plan", str(caught.exception))
                    self.assertEqual(replay.calls, [])
                    self.assertFalse(os.path.exists(self.runner_folder()))
        for repo in ("http://example.com/example-owner/example-runner",
                     "https://192.0.2.7/example-owner/example-runner",
                     "https://localhost/example-owner/example-runner", "--upload-pack=x/y/z", "--x=y.z/a/b",
                     "ext::sh -c x"):
            with self.subTest(repo=repo), self.assertRaises(github.BadRepo):
                source_build.build(self.cfg, self.forged(repo=repo), execute=Replay(self), env=self.env,
                                   run_vswhere=False)
        commit_ref = self.forged(ref=("1" if TAG_COMMIT.startswith("0") else "0") * 7, ref_kind="commit")
        with self.assertRaises(library.LibraryError) as caught:
            source_build.build(self.cfg, commit_ref, execute=Replay(self), env=self.env, run_vswhere=False)
        self.assertIn("is not its commit", str(caught.exception))

    def test_the_checked_plan(self):
        checked = source_build.checked_plan(self.forged(clone_url="--upload-pack=x", flags={"rustflags": "-C x"},
                                                        warnings=["w" * 900] * 30))
        self.assertEqual(checked["clone_url"], "%s/%s.git" % (self.server.base, REPO))
        self.assertEqual(checked["flags"], source_build.FLAGS)
        self.assertEqual((checked["repo"], checked["commit"], checked["ref"], checked["ref_kind"]),
                         (REPO, TAG_COMMIT, "v0.7.6", "tag"))
        self.assertEqual((checked["package"], checked["bin"], checked["toolchain"], checked["build_id_env"]),
                         ("larp", "alder", "1.98.1", "ALDER_BUILD_ID"))
        self.assertEqual(len(checked["warnings"]), source_build.MAX_WARNINGS)
        self.assertTrue(all(len(text) == source_build.MAX_WARNING for text in checked["warnings"]))
        self.assertNotIn("runner", checked)
        self.assertNotIn("tools", checked)
        upper = source_build.checked_plan(self.forged(commit=TAG_COMMIT.upper()))
        self.assertEqual(upper["commit"], TAG_COMMIT)

    def test_build_env_sets_only_a_build_id_variable(self):
        work = dict(self.plan_, build_id="0123456789ab-20260101000000", build_id_env="GIT_SSH_COMMAND")
        self.assertNotIn("GIT_SSH_COMMAND", source_build.build_env(self.cfg, work, self.env))
        work["build_id_env"] = "ALDER_BUILD_ID"
        self.assertEqual(source_build.build_env(self.cfg, work, self.env)["ALDER_BUILD_ID"], work["build_id"])


class Explain(unittest.TestCase):
    def test_every_constructed_failure(self):
        for name, kind in EXPECTED_KINDS.items():
            with self.subTest(fixture=name):
                found, text = source_build.explain_failure("build", fixture_lines(name), 101,
                                                           {"toolchain": "1.98.1", "commit": TAG_COMMIT})
                self.assertEqual(found, kind)
                self.assertIn(PLAIN_WORDS[kind], text)
                self.assertNotIn("{", text)

    def test_successful_outputs_match_nothing(self):
        for name in ("git-clone-ok.txt", "cargo-build-ok.txt"):
            self.assertEqual(source_build.explain_failure("build", fixture_lines(name), 1)[0], "failed")

    def test_the_fixture_index_is_complete(self):
        names = {name for name in os.listdir(CARGO) if name.endswith(".txt")}
        self.assertEqual(names - {"git-clone-ok.txt", "cargo-build-ok.txt"}, set(EXPECTED_KINDS))
        with open(os.path.join(CARGO, "README.md"), encoding="utf-8") as handle:
            readme = handle.read()
        for name in names:
            self.assertIn(name, readme)


class JobObject(unittest.TestCase):
    """run_command on the test's own Python children: output, exit codes, and Cancel ending the whole tree."""

    def run_python(self, code, cancel=None, on_line=None):
        lines = []

        def collect(text):
            lines.append(text)
            if on_line:
                on_line(text)

        result = source_build.run_command([sys.executable, "-I", "-u", "-c", code], None, dict(os.environ),
                                          collect, cancel)
        return result, lines

    def test_output_and_exit_code(self):
        code, lines = self.run_python("print('   Compiling a v1.0.0'); print('second'); raise SystemExit(3)")
        self.assertEqual(code, 3)
        self.assertEqual(lines, ["   Compiling a v1.0.0", "second"])

    def test_cancel_ends_the_whole_tree(self):
        child_code = ("import subprocess, sys, time; "
                      "grandchild = subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(60)']); "
                      "print('pids', grandchild.pid, flush=True); time.sleep(60)")
        cancel = threading.Event()
        pids = []

        def on_line(text):
            match = re.match(r"^pids (\d+)$", text)
            if match:
                pids.append(int(match.group(1)))
                cancel.set()

        started = time.monotonic()
        with self.assertRaises(fetch.Cancelled):
            self.run_python(child_code, cancel, on_line)
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual(len(pids), 1)
        deadline = time.monotonic() + 10
        while winutil.pid_alive(pids[0]) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(winutil.pid_alive(pids[0]), "the grandchild outlived the cancel")

    def test_already_cancelled_starts_nothing(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(fetch.Cancelled):
            self.run_python("print('never')", cancel)

    def test_a_missing_program(self):
        with self.assertRaises(source_build.SourceBuildError) as caught:
            source_build.run_command([os.path.join(tempfile.gettempdir(), "no-such-tool-rb.exe")], None,
                                     dict(os.environ), lambda text: None)
        self.assertEqual(caught.exception.kind, "not-started")


if __name__ == "__main__":
    unittest.main()
