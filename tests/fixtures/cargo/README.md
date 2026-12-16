<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Constructed tool outputs for the source-build tests (WP-E2)

Each `*.txt` file is the console output of one command of a source build (git, rustup, cargo), written by hand in
the shape those tools print. None of it is a recorded log of a real build: crate names, paths (`D:\src`,
`D:\build`), versions, commits and times are made up. `tests/test_source_build.py` replays them through a stand-in
for the command runner and checks that `source_build.explain_failure` turns each failure into its plain sentence,
and that a successful replay adds a build.

| File | Command | Expected kind |
|---|---|---|
| `git-clone-ok.txt` | git clone | (success) |
| `git-repo-not-found.txt` | git clone | `repo-missing` |
| `git-no-network.txt` | git clone | `network` |
| `git-bad-commit.txt` | git checkout | `commit-missing` |
| `rustup-toolchain-missing.txt` | cargo fetch | `toolchain` |
| `cargo-fetch-network.txt` | cargo fetch | `network` |
| `cargo-build-ok.txt` | cargo build | (success) |
| `cargo-build-linker.txt` | cargo build | `msvc` |
| `cargo-build-dxc.txt` | cargo build | `dxc` |
| `cargo-build-shader.txt` | cargo build | `shader` |
| `cargo-build-locked.txt` | cargo build | `locked` |
| `cargo-build-compile-error.txt` | cargo build | `compile` |
| `cargo-build-disk-full.txt` | cargo build | `disk-full` |
| `cargo-build-antivirus.txt` | cargo build | `blocked` |
