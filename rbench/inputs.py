# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Input: the two ways the harness presses buttons that nobody is there to press, and the way that presses none.

KeysInput    appends key lines to <run>/keys.txt, which our proxy follows and
             plays on its virtual controller. Presses happen when asked.
ScriptInput  writes the runner's own pad script before the start. Its presses
             are fixed in advance: the runner reads the file once.
NoInput      presses nothing and writes nothing: for a flight that starts a
             new game by itself and has no screen to accept.

An accept carries the game from its first screen into the loaded save. A nudge
(look left, then right) keeps the game from cutting to its idle camera.

Only KeysInput counts its presses, in `accepts` and `nudges`. The other two have no such attributes, so
getattr(device, "accepts", None) is None for them: "not counted" for a script, "nothing to press" for NoInput.
A 0 there would read as a count.
"""
import os

ACCEPT_HOLD_S = 0.200
NUDGE_HOLD_S = 0.150
ACCEPT_FIRST_S = 15
ACCEPT_EVERY_S = 5
NUDGE_EVERY_S = 25

# The key-line format: <Key> <hold seconds> <delay seconds>.
ACCEPT_LINE = "Enter 0.200 0.000\n"
NUDGE_LINES = "J 0.150 0.000\nL 0.150 0.150\n"


class KeysInput:
    """Provider shvi. Enter is button A; J and L are the right stick fully left and right."""

    name = "keys"

    def __init__(self, run_dir):
        self.path = os.path.join(run_dir, "keys.txt")
        self.accepts = 0
        self.nudges = 0

    def prepare(self, env):
        """Create the empty key file and name it to the proxy."""
        with open(self.path, "ab"):
            pass
        env["RBENCH_KEYS_FILE"] = self.path

    def _append(self, text):
        # One write per call, so that the proxy never sees half a line.
        with open(self.path, "ab") as handle:
            handle.write(text.encode("ascii"))

    def accept(self):
        self._append(ACCEPT_LINE)
        self.accepts += 1

    def nudge(self):
        self._append(NUDGE_LINES)
        self.nudges += 1


def _seconds(value):
    text = ("%.2f" % value).rstrip("0").rstrip(".")
    return text + "s"


def pad_script(accept_until_s, run_seconds):
    """The text of a pad script in the runners' format (one step a line,
    "<seconds>s <what>", times counted from the process start): one accept
    every 5 s from second 15 to accept_until_s, and a look nudge every 25 s
    until run_seconds."""
    lines = [
        "# rbench pad script: accepts through the first screens, then look nudges against the idle camera",
        "# accepts every %d s from %d s to %d s; nudges every %d s to %d s"
        % (ACCEPT_EVERY_S, ACCEPT_FIRST_S, accept_until_s, NUDGE_EVERY_S, run_seconds),
    ]
    steps = []
    moment = ACCEPT_FIRST_S
    while moment <= accept_until_s:
        steps.append((float(moment), "press A %d" % round(ACCEPT_HOLD_S * 1000)))
        moment += ACCEPT_EVERY_S
    # Midway between two accepts, so that a nudge never overlaps a press.
    moment = NUDGE_EVERY_S + 2.5
    while moment <= run_seconds:
        steps.append((moment, "stick r -1 0"))
        steps.append((moment + NUDGE_HOLD_S, "stick r 1 0"))
        steps.append((moment + 2 * NUDGE_HOLD_S, "stick r 0 0"))
        moment += NUDGE_EVERY_S
    steps.sort(key=lambda step: step[0])
    lines += ["%s %s" % (_seconds(when), what) for when, what in steps]
    return "\n".join(lines) + "\n"


class ScriptInput:
    """Any provider. The script is written once, before the start; accept and
    nudge do nothing afterwards, because the runner cannot be told anything new."""

    name = "script"

    def __init__(self, run_dir, runner, max_run_s):
        self.path = os.path.join(run_dir, "input-script.txt")
        self.runner = runner
        self.max_run_s = int(max_run_s)

    def prepare(self, env):
        """Write the script and name it to the runner (P_INPUT_SCRIPT)."""
        with open(self.path, "w", encoding="ascii", newline="\n") as handle:
            handle.write(pad_script(self.runner.accept_until_s, self.max_run_s))
        env[self.runner.var("INPUT_SCRIPT")] = self.path

    def accept(self):
        pass

    def nudge(self):
        pass


class NoInput:
    """A flight that needs no button: the game starts as a new game by itself, and such flights were flown without
    an accept or a nudge. Nothing is pressed, no file is written and no variable is set.

    It has no `accepts` and no `nudges` on purpose (see the module text): with an attribute set to None, a reader
    that formats the count as a number would fail in the middle of a run."""

    name = "none"

    def prepare(self, env):
        """Nothing to prepare: the environment stays as it is."""

    def accept(self):
        pass

    def nudge(self):
        pass


def make_input(method, run_dir, runner, max_run_s):
    if method == "keys":
        return KeysInput(run_dir)
    if method == "script":
        return ScriptInput(run_dir, runner, max_run_s)
    if method == "none":
        return NoInput()
    raise ValueError("unknown input method %r" % method)
