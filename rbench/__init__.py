# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench: measure and compare runner builds on your PC.

The version below is the single source of rbench's version (design 8.4): semantic MAJOR.MINOR.PATCH. The
launchers' version resource (launcher/build.cmd), the proxy's (proxy/build.cmd), the installer
(installer/rbench.iss reads it from rbench.exe), the release tag (v<version>, checked by
.github/workflows/release.yml) and every run's "tool version" come from here.
"""
__version__ = "0.4.0"
