# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""NVIDIA's Streamline layer in the runners: whether a runner loads it, and the switch that makes it.

With frame generation off, as in rbench's presets, some runners load Streamline all the same and some leave it out,
because it costs a little speed and does nothing then. That is a trait of the runner, so by default rbench leaves it
as it is and names the difference in a comparison. A job with streamline "always" asks for the layer in every runner
that has a switch for it: <P>_STREAMLINE_LAZY=0, a name found in the runner's program. A runner without the switch
starts as it always does; one that cannot load the layer without frame generation stays without it, and the run's
check conditions.streamline says so.
"""
from . import settings_ini

CHOICES = ("runner", "always")
SWITCH = "STREAMLINE_LAZY"


def always_variables(exe, prefix):
    """{variable: "0"} for a runner whose program has the switch, else {}."""
    name = "%s_%s" % (prefix, SWITCH)
    return {name: "0"} if exe and name in (settings_ini.strings_in_exe(exe, (name,)) or ()) else {}


def variables_of_run(run):
    """The variables a run's `streamline` block (run.json) says rbench set."""
    block = run.get("streamline") if isinstance(run, dict) else None
    found = block.get("variables") if isinstance(block, dict) else None
    return found if isinstance(found, dict) else {}


def asked_always(run):
    block = run.get("streamline") if isinstance(run, dict) else None
    return isinstance(block, dict) and block.get("asked") == "always"
