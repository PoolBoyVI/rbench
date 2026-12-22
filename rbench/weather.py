# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The route's weather in the runners: what rbench switches off so that it stays for the whole flight.

The route sets one weather at the start of each pass, and the game keeps a weather set that way. Some runners carry a
fix of their own for the story game: a weather that stays set while the player roams free counts as stuck, and after a
while the runner lets the game change it again. In a flight that is another scene from pass to pass, and another one
than every other runner drew. Such a fix has a switch, <P>_WEATHER_FIX, a name found in the runner's program; for a
route that sets the weather rbench sets it to 0, which is the game's own weather, as in the runners without the fix.
The user's own play is left alone. Whether the weather stayed is read back during the flight (check run.weather).
"""
from . import settings_ini

SWITCH = "WEATHER_FIX"


def set_by_route(plugin_env):
    """Whether the plugin's block (route.plugin_env) asks for a weather in any pass."""
    return any(name.endswith("_FLIGHT_WEATHER") and str(value) not in ("", "0") for name, value in plugin_env.items())


def hold_variables(exe, prefix):
    """{variable: "0"} for a runner whose program has the switch, else {}."""
    return settings_ini.switch_variables(exe, prefix, SWITCH, "0")


def variables_of_run(run):
    """The variables a run's `weather` block (run.json) says rbench set."""
    block = run.get("weather") if isinstance(run, dict) else None
    found = block.get("variables") if isinstance(block, dict) else None
    return found if isinstance(found, dict) else {}
