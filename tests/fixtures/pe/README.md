<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Synthetic PE images for the runner tests (WP-E2)

`pe_builder.py` builds Windows program images in memory, field by field, for `tests/test_inspect_exe.py`,
`tests/test_library.py`, `tests/test_hosts.py` and `tests/test_source_build.py`. Nothing here comes from a real
program: the headers, exports, imports and strings are constructed, the code section is a single `ret`, and the
images are never started.

- `build_pe(...)`: a PE32+ (or PE32) image with chosen exports (`D3D12SDKVersion`, `D3D12SDKPath`), static and
  delay-loaded imports, machine, subsystem, DLL flag and extra strings; `truncate=` cuts it short.
- `runner_pe(prefix, build_id, ...)`: a constructed runner of the family (the export, the static `xinput1_4.dll`
  import, the prefix's environment-variable names, `--execute`, a build id such as `LIMITALDER-BUILD-ID:dev;`).
- `d3d12_core_pe(version)`: a constructed `D3D12Core.dll` exporting its SDK version.
- `write_runner_folder(...)` / `install_d3d12_runtime(...)`: folders like a release or a cargo output, and a shared
  runtime where `rbench.runtimes` looks for it, made of the images above and placeholder bytes.
