# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import unittest

from rbench import display

INTERNAL = {"technology": "internal", "internal": True, "name": None, "width": 1920, "height": 1200,
            "refresh_hz": 120.0}
EMBEDDED_DP = {"technology": "displayport_embedded", "internal": True, "name": None, "width": 1920, "height": 1200,
               "refresh_hz": 120.0}
HDMI = {"technology": "hdmi", "internal": False, "name": "Big Screen", "width": 3840, "height": 2160,
        "refresh_hz": 59.94}


def state(lid=1, console=1, monitor=1, monitors=(INTERNAL,), reasons=None):
    return display.make_state(lid, console, monitor, None if monitors is None else list(monitors), reasons)


def run_with(start, end, flags=()):
    return {"display_state": {"start": start, "end": end}, "flags": list(flags)}


class JudgeTest(unittest.TestCase):
    def test_the_case_of_2026_12_15(self):
        # Lid closed, Windows says the console display is on, the internal panel is the only active display.
        found = state(lid=0, console=1, monitors=[INTERNAL])
        self.assertEqual((found["lid"], found["console_display"], found["monitor_power"]), ("closed", "on", "on"))
        self.assertIs(found["shown"], False)
        self.assertIn("the lid is closed and no other screen is active (internal panel 1920x1200@120 Hz)",
                      found["shown_reason"])

    def test_every_internal_technology_counts_as_the_panel(self):
        for technology in display.INTERNAL_TECHNOLOGIES:
            self.assertTrue(display.is_internal(technology))
            panel = dict(INTERNAL, technology=technology)
            self.assertIs(state(lid=0, monitors=[panel])["shown"], False, technology)
        for technology in ("hdmi", "displayport_external", "dvi", "indirect_virtual", "unknown_99"):
            self.assertFalse(display.is_internal(technology))

    def test_lid_closed_with_an_external_display(self):
        found = state(lid=0, monitors=[EMBEDDED_DP, HDMI])
        self.assertIs(found["shown"], True)
        self.assertIn("the picture goes to the external display (hdmi display \"Big Screen\" 3840x2160@59.94 Hz)",
                      found["shown_reason"])

    def test_display_off_is_never_shown(self):
        for lid in (0, 1, None):
            self.assertIs(state(lid=lid, console=0, monitors=[HDMI])["shown"], False)

    def test_lid_open_or_no_lid(self):
        self.assertIs(state(lid=1, console=1)["shown"], True)
        self.assertIs(state(lid=1, console=2)["shown"], True)
        desktop = state(lid=None, console=1, monitors=[HDMI])
        self.assertIs(desktop["shown"], True)
        self.assertIsNone(desktop["lid"])

    def test_what_cannot_be_told(self):
        self.assertIsNone(state(lid=0, monitors=None)["shown"])          # closed, displays unreadable
        self.assertIsNone(state(lid=1, console=None)["shown"])           # display state unreadable
        self.assertIsNone(state(lid=1, console=1, monitors=[])["shown"])  # no active display reported
        self.assertIs(state(lid=0, console=1, monitors=[])["shown"], False)
        self.assertIsNone(state(None, None, None, None)["shown"])

    def test_raw_values(self):
        found = state(lid=7, console=9, monitor=1, reasons={"monitor_power": "stale reason"})
        self.assertIsNone(found["lid"])
        self.assertIsNone(found["console_display"])
        self.assertIn("7", found["reasons"]["lid"])
        self.assertIn("9", found["reasons"]["console_display"])
        self.assertNotIn("monitor_power", found["reasons"])                # a field with a value has no reason
        self.assertEqual(state(console=2)["console_display"], "dimmed")


class PreflightTest(unittest.TestCase):
    def test_levels(self):
        level, detail = display.preflight_level(state(lid=0))
        self.assertEqual(level, "fail")
        self.assertIn("With the lid closed and no other screen the game's frames are never shown, PresentMon records "
                      "nothing, and a closed laptop cools differently: open the lid (or connect a screen)", detail)
        level, detail = display.preflight_level(state(console=0))
        self.assertEqual(level, "fail")
        self.assertIn("switched the display off", detail)
        level, detail = display.preflight_level(state(lid=0, monitors=[HDMI]))
        self.assertEqual(level, "warn")
        self.assertIn("keep the lid the same for every run you compare", detail)
        level, detail = display.preflight_level(state(console=2))
        self.assertEqual(level, "warn")
        self.assertIn("dimmed", detail)
        level, detail = display.preflight_level(state(lid=None, console=None, monitors=None,
                                                      reasons={"monitors": "QueryDisplayConfig returned error 5"}))
        self.assertEqual(level, "note")
        self.assertIn("cannot be told", detail)
        self.assertIn("QueryDisplayConfig returned error 5", detail)
        self.assertEqual(display.preflight_level(state()), ("ok", "lid open, display on: internal panel "
                                                                  "1920x1200@120 Hz"))
        self.assertEqual(display.preflight_level(state(lid=None, monitors=[HDMI]))[0], "ok")
        self.assertEqual(display.preflight_level(None)[0], "note")

    def test_a_closed_lid_whose_screens_cannot_be_read_warns(self):
        # QueryDisplayConfig failed with the lid closed: the frames may or may not be seen, the cooling differs.
        found = state(lid=0, monitors=None, reasons={"monitors": "QueryDisplayConfig returned error 5"})
        self.assertIsNone(found["shown"])
        level, detail = display.preflight_level(found)
        self.assertEqual(level, "warn")
        self.assertIn("monitors: QueryDisplayConfig returned error 5", detail)
        self.assertIn("a closed laptop cools differently from an open one: open the lid (or connect a screen), and "
                      "keep the lid the same for every run you compare", detail)
        self.assertNotIn("external", detail)
        # Unknown without a closed lid stays a note.
        self.assertEqual(display.preflight_level(state(lid=1, console=None))[0], "note")
        self.assertEqual(display.preflight_level({"shown": ["damaged"]})[0], "note")

    def test_a_closed_lid_with_the_display_off_names_the_lid(self):
        # A laptop left closed past the display-off timeout: waking the display would show nothing.
        level, detail = display.preflight_level(state(lid=0, console=0, monitor=0))
        self.assertEqual(level, "fail")
        self.assertTrue(detail.startswith(
            "the lid is closed and no other screen is active (internal panel 1920x1200@120 Hz), and Windows has "
            "switched the display off. With the lid closed and no other screen the game's frames are never shown, "
            "PresentMon records nothing, and a closed laptop cools differently: open the lid (or connect a screen) "
            "and keep the display on; see "), detail)
        self.assertNotIn("move the mouse", detail)
        level, detail = display.preflight_level(state(lid=0, console=0, monitors=None))
        self.assertEqual(level, "fail")
        self.assertIn("the lid is closed and whether another screen is active cannot be read, and Windows has switched "
                      "the display off", detail)
        self.assertIn("open the lid (or connect a screen) and keep the display on", detail)
        # With an external screen the display is what to wake; the closed lid still changes the cooling.
        level, detail = display.preflight_level(state(lid=0, console=0, monitors=[HDMI]))
        self.assertEqual(level, "fail")
        self.assertIn("Wake the display (move the mouse) and keep it on; the lid is closed too (the picture goes to "
                      "hdmi display \"Big Screen\" 3840x2160@59.94 Hz): a closed laptop cools differently", detail)
        # With the lid open only the display is named.
        level, detail = display.preflight_level(state(lid=1, console=0))
        self.assertTrue(detail.startswith("Windows has switched the display off"), detail)
        self.assertNotIn("lid", detail)
        self.assertIn("and the lid is closed (active: internal panel",
                      state(lid=0, console=0, monitor=0)["shown_reason"])

    def test_stand_ins(self):
        expected = {"open": True, "lid_closed": False, "lid_closed_external": True, "off": False, "dimmed": True,
                    "unknown": None}
        for variant, shown in expected.items():
            found = display.fake_state(variant)
            self.assertIs(found["shown"], shown, variant)
            self.assertEqual(found["source"], "stand-in")
        self.assertIs(display.fake_state("")["shown"], True)
        self.assertEqual(display.fake_state("lid_closes", "start")["lid"], "open")
        self.assertEqual(display.fake_state("lid_closes", "end")["lid"], "closed")
        wrong = display.fake_state("sideways")
        self.assertIsNone(wrong["shown"])
        self.assertIn("RBENCH_FAKE_DISPLAY=sideways", wrong["reasons"]["lid"])
        self.assertTrue(display.describe(display.fake_state("open")).startswith("stand-in: lid open"))


class RunRecordTest(unittest.TestCase):
    def test_flags(self):
        open_, closed = state(), state(lid=0)
        external = state(lid=0, monitors=[HDMI])
        self.assertEqual(display.run_flags(open_, open_), [])
        self.assertEqual(display.run_flags(closed, None), ["display_not_shown"])
        self.assertEqual(display.run_flags(open_, closed), ["display_not_shown", "lid_changed"])
        self.assertEqual(display.run_flags(open_, external), ["lid_changed"])
        self.assertEqual(display.run_flags(open_, state(lid=None)), [])          # an unknown lid is no change

    def test_check(self):
        open_, closed = state(), state(lid=0)
        external, unknown = state(lid=0, monitors=[HDMI]), state(console=None)
        status, want, observed, evidence = display.check({})
        self.assertEqual((status, observed), ("unknown", ""))
        self.assertIn("does not record the display state", evidence)
        status, _, observed, evidence = display.check(run_with(open_, closed))
        self.assertEqual(status, "fail")
        self.assertIn("end: lid closed", observed)
        self.assertIn("at the end: the lid was closed and no other screen was active, so no frame was shown", evidence)
        self.assertEqual(display.check(run_with(closed, closed))[0], "fail")
        self.assertEqual(display.check(run_with(state(console=0), open_))[0], "fail")
        status, _, _, evidence = display.check(run_with(open_, external))
        self.assertEqual(status, "warn")
        self.assertIn("open at the start and closed at the end", evidence)
        status, _, _, evidence = display.check(run_with(external, external))
        self.assertEqual(status, "warn")
        self.assertIn("compare this run only with runs made the same way", evidence)
        self.assertEqual(display.check(run_with(open_, None))[0], "unknown")
        self.assertEqual(display.check(run_with(open_, unknown))[0], "unknown")
        status, _, observed, evidence = display.check(run_with(open_, open_))
        self.assertEqual((status, evidence), ("pass", "run.json display_state"))
        self.assertEqual(display.check({"display_state": "odd"})[0], "unknown")

    def test_explanation_verdict_and_words(self):
        open_, closed, off = state(), state(lid=0), state(console=0)
        self.assertEqual(display.not_shown_explanation(run_with(open_, closed)), display.NOT_SHOWN_LID)
        self.assertEqual(display.NOT_SHOWN_LID,
                         "the lid was closed and no other screen was active, so no frame was shown")
        self.assertEqual(display.not_shown_explanation(run_with(off, open_)), display.NOT_SHOWN_OFF)
        self.assertIsNone(display.not_shown_explanation(run_with(open_, open_)))
        self.assertIsNone(display.not_shown_explanation({}))
        reasons, warnings = display.verdict_notes(run_with(open_, closed))
        self.assertEqual(len(reasons), 1)
        self.assertIn("could not be seen on any screen", reasons[0])
        self.assertEqual(warnings, [display.FLAG_WORDS["lid_changed"]])
        self.assertEqual(display.verdict_notes(run_with(open_, open_)), ([], []))
        self.assertEqual(display.verdict_notes({"flags": ["display_not_shown"]})[0],
                         [display.FLAG_WORDS["display_not_shown"]])
        external = state(lid=0, monitors=[HDMI])
        self.assertIn("cools differently", display.verdict_notes(run_with(external, external))[1][0])
        self.assertEqual(display.lid_words(run_with(open_, open_)), "open")
        self.assertEqual(display.lid_words(run_with(open_, closed)), "open at the start, closed at the end")
        self.assertEqual(display.lid_words(run_with(state(lid=None), state(lid=None))), "no lid reported")
        self.assertIsNone(display.lid_words({}))
        self.assertTrue(display.report_words(run_with(open_, open_)).startswith("at the start and at the end: lid "
                                                                                 "open"))
        self.assertIn("at the end: not recorded", display.report_words(run_with(open_, None)))
        self.assertEqual(display.report_words({}), "lid and screen not recorded")

    def test_the_lid_closed_with_the_display_off(self):
        closed_off = state(lid=0, console=0, monitor=0)
        self.assertEqual(display.not_shown_text(closed_off),
                         "the lid was closed and no other screen was active, so no frame was shown (Windows had also "
                         "switched the display off)")
        self.assertTrue(display.not_shown_explanation(run_with(state(), closed_off)).startswith(display.NOT_SHOWN_LID))
        self.assertEqual(display.not_shown_text(state(lid=0, console=0, monitors=[HDMI])),
                         display.NOT_SHOWN_OFF + "; the lid was closed as well")
        self.assertEqual(display.not_shown_text(state(lid=1, console=0)), display.NOT_SHOWN_OFF)
        self.assertEqual(display.not_shown_text({"shown": False}), display.NOT_SHOWN_RECORDED)
        status, _, _, evidence = display.check(run_with(closed_off, closed_off))
        self.assertEqual(status, "fail")
        self.assertIn(display.NOT_SHOWN_LID, evidence)
        self.assertIn("a closed laptop cools differently", evidence)
        # The display off with the lid open: nothing about cooling.
        status, _, _, evidence = display.check(run_with(state(console=0), state(console=0)))
        self.assertEqual(status, "fail")
        self.assertNotIn("cools", evidence)
        reasons, warnings = display.verdict_notes(run_with(state(console=0), state()))
        self.assertEqual(reasons, ["the game's frames could not be seen on any screen: %s; PresentMon records nothing "
                                   "then" % display.NOT_SHOWN_OFF])
        self.assertEqual(warnings, [])

    def test_a_closed_lid_names_only_the_screens_recorded(self):
        unread = state(lid=0, monitors=None, reasons={"monitors": "QueryDisplayConfig returned error 5"})
        external = state(lid=0, monitors=[HDMI])
        self.assertEqual(display.run_flags(unread, unread), [])
        status, _, _, evidence = display.check(run_with(unread, unread))
        self.assertEqual(status, "warn")
        self.assertIn("the lid was closed (whether another screen was active could not be read); a closed laptop cools "
                      "differently", evidence)
        self.assertNotIn("external", evidence)
        self.assertEqual(display.verdict_notes(run_with(unread, unread)),
                         ([], ["the lid was closed (whether another screen was active could not be read); "
                               + display.COOLING]))
        self.assertEqual(display.verdict_notes(run_with(external, external)),
                         ([], ["the lid was closed (the picture went to an external display); " + display.COOLING]))
        status, _, _, evidence = display.check(run_with(external, unread))
        self.assertEqual(status, "warn")
        self.assertIn("the lid was closed (at the start the picture went to an external display; at the end whether "
                      "another screen was active could not be read)", evidence)

    def test_a_lid_not_read_at_one_moment(self):
        # A laptop whose lid was read at the start but not at the end: Windows reports the display on even with the
        # lid closed, so the end proves nothing; and one failed reading must not split a group of equal runs.
        unread = state(lid=None, reasons={"lid": "PowerSettingRegisterNotification returned error 5"})
        self.assertIs(unread["shown"], True)                 # judged by the display alone, as on a desktop
        run = run_with(state(), unread)
        self.assertEqual(display.run_flags(state(), unread), [])
        status, _, _, evidence = display.check(run)
        self.assertEqual(status, "unknown")
        self.assertIn("the lid was open at the start but was not read at the end (PowerSettingRegisterNotification "
                      "returned error 5), so whether it was open for the whole run is not known", evidence)
        self.assertIn("was not read at the start", display.check(run_with(unread, state()))[3])
        self.assertEqual(display.lid_words(run), "open")
        self.assertEqual(display.lid_words(run_with(unread, state(lid=0, monitors=[HDMI]))), "closed")
        self.assertEqual(display.lid_words(run_with(state(), None)), "open")
        self.assertEqual(display.lid_words(run_with(unread, unread)), "no lid reported")
        # A desktop: no lid at either moment, judged by its display.
        desktop = state(lid=None, monitors=[HDMI])
        self.assertEqual(display.check(run_with(desktop, desktop))[0], "pass")
        self.assertEqual(display.lid_words(run_with(desktop, desktop)), "no lid reported")

    def test_a_damaged_record_never_raises(self):
        # run.json is a file anyone can edit: values of the wrong type are read as not recorded.
        damaged = {"lid": ["closed"], "console_display": ["on"], "monitors": 5, "shown": ["no"], "reasons": [1],
                   "shown_reason": None}
        samples = [damaged, dict(damaged, monitors=["x", None]), dict(damaged, lid={"a": 1}, shown=False),
                   dict(damaged, monitors=[{"internal": True}, "x"], lid="closed", shown=False)]
        for sample in samples:
            for run in ({"display_state": {"start": sample, "end": state()}, "flags": "x"},
                        {"display_state": {"start": sample, "end": sample}}):
                for function in (display.lid_words, display.check, display.verdict_notes, display.report_words,
                                 display.not_shown_explanation):
                    function(run)
            display.run_flags(sample, state())
            display.describe(sample)
            display.preflight_level(sample)
        self.assertEqual(display.lid_words(run_with(damaged, damaged)), "no lid reported")
        self.assertEqual(display.lid_words(run_with(damaged, state(lid=0, monitors=[HDMI]))), "closed")
        self.assertEqual(display.run_flags(damaged, state(lid=0, monitors=[HDMI])), [])
        self.assertEqual(display.describe(damaged), "lid state unknown, display state unknown, the active displays "
                                                    "cannot be read; shown not recorded")
        self.assertEqual(display.check(run_with(damaged, damaged))[0], "unknown")
        self.assertEqual(display.not_shown_text(samples[3]), display.NOT_SHOWN_LID)

    def test_words_are_ascii(self):
        texts = [display.preflight_level(state(lid=0))[1], display.describe(state()), display.NOT_SHOWN_LID]
        texts += list(display.FLAG_WORDS.values())
        texts += list(display.check(run_with(state(), state(lid=0)))[1:])
        for text in texts:
            self.assertTrue(text.isascii(), text)


if __name__ == "__main__":
    unittest.main()
