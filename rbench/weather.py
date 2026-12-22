# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The weather of a flight: the one a job asks for, and what rbench switches in the runners so that all of them draw it.

The route file gives every zone one weather (sunny). A job may ask for another one of CHOICES: the plugin then gets
that weather for every pass instead (applied), so the run has another route fingerprint and is ranked only with runs in
the same weather.

The plugin sets the weather at the start of each pass, and the game keeps a weather set that way. Two things in the
runners change that, each with a switch whose name is found in the runner's program:

- <P>_WEATHER_FIX: a fix for the story game. A weather that stays set while the player roams free counts as stuck, and
  after a while the runner lets the game change it again. In a flight that is another scene from pass to pass, and
  another one than every other runner drew. rbench sets it to 0: the game's own weather, as in the runners without it.
- <P>_RAIN_FIX: the game leaves most falling rain out while the player roams free; some runners bring it back, by
  default or on request. For a rainy flight rbench sets it to 1, so that it rains in every runner that can do it.

The user's own play is left alone. What the game really showed is read back during the flight (checks run.weather and
run.weather_asked) and, for the rain, from the runner's log (run.rain).
"""
from . import settings_ini

HOLD_SWITCH = "WEATHER_FIX"
RAIN_SWITCH = "RAIN_FIX"
RAIN_FALLS = "rain fix: driving falling rain"       # the runner's log line when its rain fix draws the drops

# A choice's own words: what the game may show for it. The game turns a general name into the type of the season the
# save stands in ("sunny" into "am_sunny"), so the read-back is seldom the name that was set.
_KINDS = {
    "sunny": ("sunny",),
    "overcast": ("overcast", "overcast_light", "overcastdark", "dark_overcast"),
    "fog": ("fog", "veryfoggy", "misty"),
    "rain": ("rain", "heavyrain", "shower", "shower_clear", "shower_mixed", "drizzle"),
}
CHOICES = tuple(_KINDS)
WET = ("rain",)
# Other weathers of the game, only to name what a read-back says.
_OTHERS = ("clear", "highpressure", "clouds", "scattered_clouds", "mixed", "mixed_heavy", "haze", "thunder",
           "thunder_lightning", "thunder_storm", "thunderstorm", "tropical_storm", "hurricane", "hail", "sandstorm")
_SEASONS = ("", "_sp", "_su", "_au", "_wi")


def name_hash(name):
    """The game's hash of a name (Jenkins one-at-a-time, lower case)."""
    value = 0
    for byte in name.lower().encode("ascii"):
        value = (value + byte) & 0xFFFFFFFF
        value = (value + (value << 10)) & 0xFFFFFFFF
        value ^= value >> 6
    value = (value + (value << 3)) & 0xFFFFFFFF
    value ^= value >> 11
    return (value + (value << 15)) & 0xFFFFFFFF


_NAMES = {name_hash(start + word + season): (start + word + season, word)
          for word in [word for words in _KINDS.values() for word in words] + list(_OTHERS)
          for start in ("", "am_") for season in _SEASONS}


def name_of(value):
    """"am_sunny (1475689573)", or the number alone when rbench does not know the name."""
    return "%s (%s)" % (_NAMES[value][0], value) if value in _NAMES else str(value)


def shows(choice, value):
    """Whether a read-back hash is this choice's weather; None when rbench does not know the hash."""
    return _NAMES[value][1] in _KINDS[choice] if value in _NAMES else None


def own_of(route):
    """The choice every zone of a route is flown in by itself, or None when they differ or have no such weather."""
    found = {(zone["settings"].get("FLIGHT_WEATHER"), zone["settings"].get("FLIGHT_WEATHER_AFTER_HALF", "0"))
             for zone in route["zones"]}
    return next((choice for choice in CHOICES if found == {(str(name_hash(choice)), "0")}), None)


def applied(route, choice):
    """The route flown in another weather: a copy whose zones carry it, with "chosen_weather" set. The route itself
    when nothing else than its own weather is asked for. ValueError for a weather that is no choice."""
    if choice is None or choice == own_of(route):
        return route
    if choice not in CHOICES:
        raise ValueError("weather must be one of %s, not %r" % (", ".join(CHOICES), choice))
    zones = [dict(zone, settings=dict(zone["settings"], FLIGHT_WEATHER=str(name_hash(choice)),
                                      FLIGHT_WEATHER_AFTER_HALF="0")) for zone in route["zones"]]
    return dict(route, zones=zones, chosen_weather=choice)


def set_by_route(plugin_env):
    """Whether the plugin's block (route.plugin_env) asks for a weather in any pass."""
    return any(name.endswith("_FLIGHT_WEATHER") and str(value) not in ("", "0") for name, value in plugin_env.items())


def switches(exe, prefix, choice=None):
    """{variable: value} rbench sets for a flight in this weather, of the switches the runner's program has."""
    found = settings_ini.switch_variables(exe, prefix, HOLD_SWITCH, "0")
    if choice in WET:
        found = dict(found, **settings_ini.switch_variables(exe, prefix, RAIN_SWITCH, "1"))
    return found


def variables_of_run(run):
    """The variables a run's `weather` block (run.json) says rbench set."""
    block = run.get("weather") if isinstance(run, dict) else None
    found = block.get("variables") if isinstance(block, dict) else None
    return found if isinstance(found, dict) else {}


def choice_of_run(run):
    """The weather the run asked for instead of the route's own, or None."""
    block = run.get("route") if isinstance(run, dict) else None
    found = block.get("weather") if isinstance(block, dict) else None
    return found if found in CHOICES else None


def rain_switched_on(run):
    """Whether rbench set the runner's switch for falling rain in this run."""
    return any(name.endswith("_" + RAIN_SWITCH) for name in variables_of_run(run))
