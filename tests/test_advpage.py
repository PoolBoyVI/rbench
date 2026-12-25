# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench.advpage: the Advanced tab's own settings (advanced-page.json in the data folder).

What is checked: the first state, the form Python holds a document to and every sentence it refuses one with, what
load() says of a file that is missing, good, damaged, from a newer rbench or cannot be opened, and that a save
writes the file in one step and keeps a file it could not use beside the new one. Every id here is made up.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import copy
import errno
import json
import unittest
from unittest import mock

import core_support
from rbench import advpage, api, paths

OLD_RUN, NEW_RUN = "20261201T100000Z-alder-a", "20261201T102000Z-alder-a"
FIRST = {
    "schema": "rbench-advanced-page-1",
    "table": {"rows": "runs", "columns": [], "sort": [], "filters": [], "q": ""},
    "screens": [],
    "chart": {"type": "candles", "scale": "usual", "scope": "zone", "step_s": None, "panes": ["stutters"],
              "marks": []},
    "watch": [],
    "base": None,
    "layout": {"panes": [{"id": "chart", "size": None, "open": True}, {"id": "table", "size": None, "open": True}]},
    "colours": {"change": "blue-orange"},
    "live": {"open_on_start": False, "measured": False}}
SET = {"name": "Zones that stutter", "rows": "zones", "columns": ["runner", "build_label", "zone", "fps", "stutters"],
       "sort": [{"key": "stutters", "dir": "desc"}], "filters": [{"key": "stutters", "op": "ge", "value": 3}], "q": ""}
USED = {
    "schema": "rbench-advanced-page-1",
    "table": {"rows": "zones", "columns": ["runner", "build_label", "zone", "fps", "stutters"],
              "sort": [{"key": "stutters", "dir": "desc"}, {"key": "fps", "dir": "asc"}],
              "filters": [{"key": "stutters", "op": "ge", "value": 3}, {"key": "runner", "op": "in",
                                                                         "value": ["alder", "birch"]},
                          {"key": "practice", "op": "is", "value": False},
                          {"key": "label", "op": "has", "value": "two  blanks stay"},
                          {"key": "vram_mb", "op": "known", "value": None},
                          {"key": "fps", "op": "le", "value": 59.5}], "q": "alder  v1"},
    "screens": [SET],
    "chart": {"type": "line", "scale": "all", "scope": "flight", "step_s": 2.5, "panes": ["stutters", "memory", "ram"],
              "marks": ["checkpoint", "hitch"]},
    "watch": [NEW_RUN, OLD_RUN],
    "base": {"kind": "build", "runner": "alder", "build": "rel-v1.1.0-1a1a1a1a"},
    "layout": {"panes": [{"id": "chart", "size": 55, "open": True}, {"id": "table", "size": 45.5, "open": False}]},
    "colours": {"change": "none"},
    "live": {"open_on_start": True, "measured": True}}


def used(**changes):
    """USED with some top-level keys replaced."""
    document = copy.deepcopy(USED)
    document.update(changes)
    return document


def refusal(document):
    """The sentence a document is refused with."""
    try:
        advpage.checked(document)
    except advpage.ConfigError as error:
        return str(error)
    raise AssertionError("the document was not refused: %r" % (document,))


class Form(unittest.TestCase):

    def test_the_first_state(self):
        self.assertEqual(advpage.defaults(), FIRST)
        self.assertEqual(list(advpage.defaults()), list(FIRST), "the keys in the order of the design")
        first = advpage.defaults()
        first["watch"].append(OLD_RUN)
        first["chart"]["panes"].append("memory")
        self.assertEqual(advpage.defaults(), FIRST, "every call gives a document of its own")
        self.assertEqual((advpage.SCHEMA, advpage.FILE_NAME, advpage.MAX_BYTES), (FIRST["schema"],
                                                                                   "advanced-page.json", 65536))
        self.assertEqual((advpage.MAX_SCREENS, advpage.MAX_COLUMNS, advpage.MAX_FILTERS, advpage.MAX_SORT,
                          advpage.MAX_WATCH, advpage.MAX_PANES, advpage.NAME_CHARS, advpage.VALUE_CHARS),
                         (30, 100, 30, 3, 50, 12, 60, 200))

    def test_a_good_document_is_kept_as_it_is(self):
        self.assertEqual(advpage.checked(copy.deepcopy(USED)), USED)
        self.assertEqual(advpage.checked(advpage.defaults()), FIRST)
        for base in (None, {"kind": "run", "id": OLD_RUN}, {"kind": "previous"}, {"kind": "build_before"}):
            with self.subTest(base=base):
                self.assertEqual(advpage.checked(used(base=base))["base"], base)
        # Of a base only what names it is kept: the page may hand in what the table told it about the base.
        told = {"kind": "run", "id": OLD_RUN, "runner": "alder", "build_label": "v1.0.0", "created_utc": "2026"}
        self.assertEqual(advpage.checked(used(base=told))["base"], {"kind": "run", "id": OLD_RUN})
        self.assertEqual(advpage.checked(used(base={"kind": "previous", "id": OLD_RUN}))["base"], {"kind": "previous"})
        self.assertEqual(advpage.checked(used(base=dict(USED["base"], runs=4)))["base"], USED["base"])
        # The ids of charts, panes and colours are text Python does not understand: one it never heard of is kept.
        chart = dict(USED["chart"], type="steps", panes=["a.pane-of_tomorrow"])
        self.assertEqual(advpage.checked(used(chart=chart, colours={"change": "green-red", "ground": "dark"}))[
            "chart"], chart)

    def test_a_key_left_out_gets_its_first_value(self):
        self.assertEqual(advpage.checked({}), FIRST)
        self.assertEqual(advpage.checked({"schema": "rbench-advanced-page-1", "watch": [NEW_RUN]}),
                         dict(FIRST, watch=[NEW_RUN]))
        found = advpage.checked({"table": {"rows": "zones"}, "chart": {"type": "line"}, "live": {"measured": True},
                                 "layout": {}, "screens": [{"name": "Mine"}]})
        self.assertEqual(found["table"], dict(FIRST["table"], rows="zones"))
        self.assertEqual(found["chart"], dict(FIRST["chart"], type="line"))
        self.assertEqual(found["live"], {"open_on_start": False, "measured": True})
        self.assertEqual(found["layout"], FIRST["layout"])
        self.assertEqual(found["screens"], [dict(FIRST["table"], name="Mine")])
        self.assertEqual(advpage.checked({"layout": {"panes": [{"id": "chart"}]}})["layout"],
                         {"panes": [{"id": "chart", "size": None, "open": True}]})

    def test_the_live_switches(self):
        for first in (True, False):
            for second in (True, False):
                live = {"open_on_start": first, "measured": second}
                self.assertEqual(advpage.checked(used(live=live))["live"], live)
        self.assertEqual(advpage.checked(used(live={}))["live"], {"open_on_start": False, "measured": False})
        self.assertEqual(advpage.checked(used(live={"open_on_start": True}))["live"],
                         {"open_on_start": True, "measured": False})
        self.assertEqual(refusal(used(live={"open_on_start": True, "measured": False, "x": True})),
                         "the page's settings: unknown key(s) of live: x")
        for wrong in ("yes", 1, 0, None, [True]):
            with self.subTest(value=wrong):
                self.assertEqual(refusal(used(live={"measured": wrong})),
                                 "the page's settings: live: measured must be true or false")
        self.assertEqual(refusal(used(live={"open_on_start": "no"})),
                         "the page's settings: live: open_on_start must be true or false")
        self.assertEqual(refusal(used(live=[True, False])),
                         "the page's settings: live must be an object with open_on_start and measured")

    def test_names_are_cleaned(self):
        found = advpage.checked(used(screens=[dict(SET, name="  Zones   that\u00a0 stutter ")]))
        self.assertEqual(found["screens"][0]["name"], "Zones that stutter")
        self.assertEqual(found["screens"][0], SET, "nothing else of a set is touched")
        # What a person searches for and what a filter compares with are kept to the letter.
        self.assertEqual(found["table"]["q"], "alder  v1")
        self.assertEqual(found["table"]["filters"][3]["value"], "two  blanks stay")
        sixty = "n" * 60
        self.assertEqual(advpage.checked(used(screens=[dict(SET, name=" %s " % sixty)]))["screens"][0]["name"], sixty)
        self.assertEqual(advpage.checked(used(watch=[OLD_RUN, NEW_RUN, OLD_RUN]))["watch"], [OLD_RUN, NEW_RUN],
                         "a run is watched once")
        # A whole number of any size is a number.
        huge = [{"key": "frames", "op": "le", "value": 10 ** 400}]
        self.assertEqual(advpage.checked(used(table=dict(USED["table"], filters=huge)))["table"]["filters"], huge)

    def test_what_is_refused(self):
        long_list = ["c%d" % number for number in range(101)]
        cases = (
            (["not", "an", "object"], "the page's settings must be a JSON object"),
            ("text", "the page's settings must be a JSON object"),
            ({"schema": "rbench-settings-1"},
             "the page's settings: schema must be rbench-advanced-page-1, not 'rbench-settings-1'"),
            ({"zoom": 1}, "the page's settings: unknown key(s): zoom"),
            ({"zoom": 1, "again": 2}, "the page's settings: unknown key(s): again, zoom"),
            (used(table=dict(USED["table"], zoom=1)), "the page's settings: unknown key(s) of table: zoom"),
            (used(table=[]), "the page's settings: table must be an object"),
            (used(table=dict(USED["table"], rows="map")), "the page's settings: table: rows must be runs or zones"),
            (used(table=dict(USED["table"], columns=["fps", "Frame Rate"])),
             "the page's settings: an entry of table: columns must be a short name of lower-case letters, digits, "
             "_ . and -"),
            (used(table=dict(USED["table"], columns=long_list)),
             "the page's settings: table: columns must be a list of at most 100 names"),
            (used(table=dict(USED["table"], sort=[{"key": "fps", "dir": "up"}])),
             "the page's settings: an entry of table: sort must be an object with key and dir (asc or desc)"),
            (used(table=dict(USED["table"], sort=[{"key": "fps", "dir": "asc"}] * 4)),
             "the page's settings: table: sort must be a list of at most 3 entries"),
            (used(table=dict(USED["table"], filters=[{"key": "fps", "op": "ge", "value": 1}] * 31)),
             "the page's settings: table: filters must be a list of at most 30 filters"),
            (used(table=dict(USED["table"], filters=[{"key": "fps", "op": "ge", "value": float("inf")}])),
             "the page's settings: a filter's value must be a finite number"),
            (used(table=dict(USED["table"], filters=[{"key": "fps", "op": "ge", "value": float("nan")}])),
             "the page's settings: a filter's value must be a finite number"),
            (used(table=dict(USED["table"], filters=[{"key": "fps", "op": "ge", "value": {"a": 1}}])),
             "the page's settings: a filter's value must be text, a number, true, false or a list of those"),
            (used(table=dict(USED["table"], filters=[{"key": "fps", "op": "in", "value": [[1]]}])),
             "the page's settings: a filter's value must be text, a number, true, false or a list of those"),
            (used(table=dict(USED["table"], filters=[{"key": "fps", "op": "in", "value": list(range(201))}])),
             "the page's settings: a filter's value holds more than 200 entries"),
            (used(table=dict(USED["table"], filters=[{"key": "label", "op": "has", "value": "x" * 201}])),
             "the page's settings: a filter's value is longer than 200 characters"),
            (used(table=dict(USED["table"], filters=[{"key": "fps", "op": "ge", "value": 1, "not": True}])),
             "the page's settings: a filter of table must be an object with key, op and value"),
            (used(table=dict(USED["table"], q="two\nlines")),
             "the page's settings: table: the search text holds a control character"),
            (used(table=dict(USED["table"], q="q" * 201)),
             "the page's settings: table: the search text is longer than 200 characters"),
            (used(screens=[dict(SET, name="a\x07b")]),
             "the page's settings: a saved filter set's name holds a control character"),
            (used(screens=[dict(SET, name="a"), dict(SET, name=" A ")]),
             "the page's settings: two saved filter sets are called 'A'"),
            (used(screens=[dict(SET, name="   ")]), "the page's settings: a saved filter set needs a name"),
            (used(screens=[{key: value for key, value in SET.items() if key != "name"}]),
             "the page's settings: a saved filter set needs a name"),
            (used(screens=[dict(SET, name="n" * 61)]),
             "the page's settings: a saved filter set's name is longer than 60 characters"),
            (used(screens=[dict(SET, name=7)]), "the page's settings: a saved filter set's name must be text"),
            (used(screens=[dict(SET, zoom=1)]),
             "the page's settings: unknown key(s) of the saved filter set 'Zones that stutter': zoom"),
            (used(screens=[dict(SET, name="set %d" % number) for number in range(31)]),
             "the page's settings: screens must be a list of at most 30 saved filter sets"),
            (used(screens={"name": "a"}),
             "the page's settings: screens must be a list of at most 30 saved filter sets"),
            (used(chart=dict(USED["chart"], zoom=2)), "the page's settings: unknown key(s) of chart: zoom"),
            (used(chart=dict(USED["chart"], type="Candles")),
             "the page's settings: chart: type must be a short name of lower-case letters, digits, _ . and -"),
            (used(chart=dict(USED["chart"], step_s=0)),
             "the page's settings: chart: step_s must be a number of seconds above 0 and up to 600, or null"),
            (used(chart=dict(USED["chart"], step_s=600.5)),
             "the page's settings: chart: step_s must be a number of seconds above 0 and up to 600, or null"),
            (used(chart=dict(USED["chart"], step_s=True)),
             "the page's settings: chart: step_s must be a number of seconds above 0 and up to 600, or null"),
            (used(chart=dict(USED["chart"], panes=["p%d" % number for number in range(13)])),
             "the page's settings: chart: panes must be a list of at most 12 names"),
            (used(chart=dict(USED["chart"], marks=["m%d" % number for number in range(41)])),
             "the page's settings: chart: marks must be a list of at most 40 names"),
            (used(watch=[OLD_RUN] * 51), "the page's settings: watch must be a list of at most 50 run ids"),
            (used(watch=["a run with blanks"]), "the page's settings: watch must be a list of at most 50 run ids"),
            (used(watch=OLD_RUN), "the page's settings: watch must be a list of at most 50 run ids"),
            (used(base={"kind": "best"}),
             "the page's settings: base must be null, a run, a build, previous or build_before"),
            (used(base=OLD_RUN), "the page's settings: base must be null, a run, a build, previous or build_before"),
            (used(base={"kind": "run", "id": "..\\elsewhere"}), "the page's settings: base: id must be a run id"),
            (used(base={"kind": "run"}), "the page's settings: base: id must be a run id"),
            (used(base={"kind": "build", "runner": "Alder Fork", "build": "rel-1"}),
             "the page's settings: base: runner and build must be a runner id and a build key"),
            (used(base={"kind": "build", "runner": "alder"}),
             "the page's settings: base: runner and build must be a runner id and a build key"),
            (used(layout={"panes": [{"id": "chart", "size": 101, "open": True}]}),
             "the page's settings: a pane's size must be a number from 0 to 100, or null"),
            (used(layout={"panes": [{"id": "chart", "size": None, "open": "yes"}]}),
             "the page's settings: a pane's open must be true or false"),
            (used(layout={"panes": [{"id": "chart", "width": 3}]}),
             "the page's settings: a pane of the layout must be an object with id, size and open"),
            (used(layout={"panes": [{"id": "p%d" % number} for number in range(13)]}),
             "the page's settings: layout must be an object with panes: a list of at most 12 panes"),
            (used(layout=["chart", "table"]),
             "the page's settings: layout must be an object with panes: a list of at most 12 panes"),
            (used(layout={"panes": [], "columns": 2}), "the page's settings: unknown key(s) of layout: columns"),
            (used(colours={"change": "Blue Orange"}),
             "the page's settings: the scheme of change must be a short name of lower-case letters, digits, _ . "
             "and -"),
            (used(colours={"c%d" % number: "none" for number in range(9)}),
             "the page's settings: colours must be an object of at most 8 choices"),
            (used(screens=[dict(SET, name="lone \ud800 half")]),
             "the page's settings: a text holds a character that cannot be written"),
        )
        for document, sentence in cases:
            with self.subTest(sentence=sentence):
                self.assertEqual(refusal(document), sentence)
                # api.translate answers "refused" for a ConfigError that holds these two words (it is meant for
                # another file's errors): no sentence of this page may.
                self.assertNotIn("old form", sentence)
                self.assertEqual(api.translate(advpage.ConfigError(sentence)).code, "invalid")

    def test_every_problem_is_named_at_once(self):
        sentence = refusal({"zoom": 1, "watch": "x", "live": {"measured": "yes"},
                            "screens": [dict(SET, name="a"), dict(SET, name="A"), dict(SET, name="a")]})
        self.assertEqual(sentence, "the page's settings: unknown key(s): zoom; two saved filter sets are called 'A'; "
                                   "two saved filter sets are called 'a'; watch must be a list of at most 50 run "
                                   "ids; live: measured must be true or false")

    def test_a_full_document_fits(self):
        columns = ["column_%02d_ms" % number for number in range(40)]       # as long as the engine's ids are
        filters = [{"key": "stutter_lost_ms", "op": "ge", "value": 12.5}] * 10
        full = used(watch=["202612%02dT%02d0000Z-spruce-a" % (day, hour) for day in range(1, 6)
                           for hour in range(10)],
                    screens=[{"name": "Saved filter set number %d" % number, "rows": "zones", "columns": columns,
                              "sort": [{"key": "stutters", "dir": "desc"}], "filters": filters, "q": ""}
                             for number in range(30)])
        found = advpage.checked(full)
        self.assertEqual((len(found["screens"]), len(found["watch"])), (30, 50))
        size = len((json.dumps(found, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))
        self.assertLess(size, advpage.MAX_BYTES)
        # Far more than a page can hold is refused by its size, with both figures.
        many = ["a_column_with_a_name_of_forty_characters"[:40 - len(str(number))] + str(number)
                for number in range(100)]
        huge = used(screens=[{"name": "Set %d" % number, "columns": many} for number in range(30)])
        self.assertRegex(refusal(huge), r"^the page's settings are \d{6} bytes, more than the 65536 that are kept$")


class TheFile(unittest.TestCase):

    def setUp(self):
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)
        self.work = os.path.join(self.root, "data")
        self.cfg = {"work_dir": self.work}
        self.path = os.path.join(self.work, "advanced-page.json")

    def write(self, data):
        os.makedirs(self.work, exist_ok=True)
        with open(self.path, "wb") as handle:
            handle.write(data)

    def read(self, name="advanced-page.json"):
        with open(os.path.join(self.work, name), "rb") as handle:
            return handle.read()

    def test_where_it_is_kept(self):
        self.assertEqual(paths.advanced_page_path(self.cfg), self.path)

    def test_no_file(self):
        self.assertEqual(advpage.load(self.cfg), {"settings": FIRST, "problem": None, "saved": False})
        self.assertFalse(os.path.exists(self.work), "a look makes neither the file nor its folder")

    def test_a_saved_document_is_read_back(self):
        self.assertEqual(advpage.save(self.cfg, copy.deepcopy(USED)), USED)
        self.assertEqual(advpage.load(self.cfg), {"settings": USED, "problem": None, "saved": True})
        data = self.read()
        self.assertEqual(json.loads(data.decode("utf-8")), USED)
        self.assertTrue(data.startswith(b'{\n "schema": "rbench-advanced-page-1",\n "table": {\n'), data[:60])
        self.assertTrue(data.endswith(b"}\n"))
        self.assertNotIn(b"\r", data)
        # A second save replaces the first; what the page left out is the first state again.
        self.assertEqual(advpage.save(self.cfg, {"watch": [OLD_RUN]}), dict(FIRST, watch=[OLD_RUN]))
        self.assertEqual(advpage.load(self.cfg)["settings"], dict(FIRST, watch=[OLD_RUN]))

    def test_a_name_in_any_language_is_written_as_it_is(self):
        name = "Zonen, die ruckeln \u2013 \u00fcber 3 \u00d7"
        advpage.save(self.cfg, {"screens": [dict(SET, name=name)]})
        self.assertIn(name.encode("utf-8"), self.read())
        self.assertEqual(advpage.load(self.cfg)["settings"]["screens"][0]["name"], name)

    def test_a_file_with_a_byte_order_mark_is_read(self):
        self.write(b"\xef\xbb\xbf" + json.dumps(USED).encode("utf-8"))
        self.assertEqual(advpage.load(self.cfg), {"settings": USED, "problem": None, "saved": True})

    def test_the_file_is_written_in_one_step(self):
        advpage.save(self.cfg, copy.deepcopy(USED))
        advpage.save(self.cfg, dict(FIRST, watch=[OLD_RUN]))
        self.assertEqual(os.listdir(self.work), ["advanced-page.json"], "no .tmp file is left")
        first = self.read()
        # A document that is refused touches nothing.
        with self.assertRaises(advpage.ConfigError):
            advpage.save(self.cfg, {"zoom": 1})
        self.assertEqual(os.listdir(self.work), ["advanced-page.json"])
        self.assertEqual(self.read(), first)

    def test_a_save_that_cannot_be_put_in_place_leaves_nothing_behind(self):
        advpage.save(self.cfg, copy.deepcopy(USED))
        first = self.read()
        with mock.patch.object(advpage.fileio, "replace", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(PermissionError):
                advpage.save(self.cfg, {"watch": [OLD_RUN]})
        self.assertEqual(os.listdir(self.work), ["advanced-page.json"])
        self.assertEqual(self.read(), first)

    def test_a_file_that_cannot_be_written_leaves_nothing_half_written(self):
        """A full disk in the middle of the writing: the file that was there is whole, no half of a new one is
        left, and the sentence for the page names the file without its folder."""
        advpage.save(self.cfg, copy.deepcopy(USED))
        first = self.read()
        real = open

        class Full:
            def __init__(self, handle):
                self.handle = handle

            def __enter__(self):
                return self

            def __exit__(self, *_error):
                self.handle.close()

            def write(self, text):
                self.handle.write(text[:20])
                raise OSError(errno.ENOSPC, "No space left on device", self.handle.name)

        def full(path, mode="r", *args, **more):
            handle = real(path, mode, *args, **more)
            return Full(handle) if "w" in mode else handle
        with mock.patch.object(advpage, "open", full, create=True):
            with self.assertRaises(OSError) as caught:
                advpage.save(self.cfg, {"watch": [OLD_RUN]})
        self.assertEqual(os.listdir(self.work), ["advanced-page.json"], "no half of a file is left")
        self.assertEqual(self.read(), first)
        self.assertEqual(advpage.load(self.cfg), {"settings": USED, "problem": None, "saved": True})
        sentence = advpage.not_written(caught.exception)
        self.assertEqual(sentence, "the file advanced-page.json in rbench's data folder could not be written "
                                   "(No space left on device)")
        self.assertNotIn(self.work, sentence)
        # A damaged file is not moved aside for a save that then cannot be written.
        damaged = b"not even JSON"
        self.write(damaged)
        with mock.patch.object(advpage, "open", full, create=True):
            with self.assertRaises(OSError):
                advpage.save(self.cfg, {"watch": [OLD_RUN]})
        self.assertEqual((os.listdir(self.work), self.read()), (["advanced-page.json"], damaged))
        # An error without a reason of the system's own is named by its kind.
        self.assertEqual(advpage.not_written(OSError()), "the file advanced-page.json in rbench's data folder could "
                                                         "not be written (OSError)")

    def test_a_damaged_file(self):
        sentence = ("Your settings for this page could not be read, so the page starts as new. If you save now, the "
                    "old file is kept beside the new one as advanced-page.damaged.json.")
        cases = {"no JSON": b'{"schema": "rbench-advanced-page-1", "watch": [',
                 "no text": b"\xff\xfe\x00\x01",
                 "empty": b"",
                 "not an object": b'["a", "list"]',
                 "a form that is refused": json.dumps(dict(USED, zoom=1)).encode("utf-8"),
                 "another file's schema": b'{"schema": "rbench-settings-1"}',
                 "far too large": b'{"watch": [' + b" " * (4 * advpage.MAX_BYTES) + b"]}"}
        for what, data in cases.items():
            with self.subTest(file=what):
                self.write(data)
                self.assertEqual(advpage.load(self.cfg), {"settings": FIRST, "problem": sentence, "saved": False})
                self.assertEqual(self.read(), data, "a look changes nothing")

    def test_a_file_of_a_newer_rbench(self):
        newer = json.dumps(dict(USED, schema="rbench-advanced-page-2", boards=[1, 2])).encode("utf-8")
        self.write(newer)
        self.assertEqual(advpage.load(self.cfg), {"settings": FIRST, "saved": False, "problem": (
            "Your settings for this page were saved by a newer rbench, so the page starts as new. If you save now, "
            "the newer file is kept beside the new one as advanced-page.newer.json.")})
        self.assertEqual(advpage.save(self.cfg, {"watch": [OLD_RUN]})["watch"], [OLD_RUN])
        self.assertEqual(sorted(os.listdir(self.work)), ["advanced-page.json", "advanced-page.newer.json"])
        self.assertEqual(self.read("advanced-page.newer.json"), newer)
        self.assertEqual(advpage.load(self.cfg), {"settings": dict(FIRST, watch=[OLD_RUN]), "problem": None,
                                                  "saved": True})

    def test_a_file_that_cannot_be_opened(self):
        os.makedirs(self.path)          # a folder of the file's name: opening it fails on every system
        found = advpage.load(self.cfg)
        self.assertEqual((found["settings"], found["saved"]), (FIRST, False))
        self.assertRegex(found["problem"], r"^Your settings for this page could not be read \(.+\), so the page "
                                           r"starts as new\.$")

    def test_a_save_keeps_the_damaged_file_beside(self):
        damaged = b'{"schema": "rbench-advanced-page-1", "watch": ['
        self.write(damaged)
        # A document that is refused leaves the damaged file where it is.
        with self.assertRaises(advpage.ConfigError):
            advpage.save(self.cfg, {"live": {"measured": "yes"}})
        self.assertEqual((os.listdir(self.work), self.read()), (["advanced-page.json"], damaged))
        self.assertEqual(advpage.save(self.cfg, copy.deepcopy(USED)), USED)
        self.assertEqual(sorted(os.listdir(self.work)), ["advanced-page.damaged.json", "advanced-page.json"])
        self.assertEqual(self.read("advanced-page.damaged.json"), damaged)
        self.assertEqual(advpage.load(self.cfg), {"settings": USED, "problem": None, "saved": True})
        # The last file of its kind is kept: a second damaged file takes the first one's place.
        again = b"not even JSON"
        self.write(again)
        advpage.save(self.cfg, {})
        self.assertEqual(sorted(os.listdir(self.work)), ["advanced-page.damaged.json", "advanced-page.json"])
        self.assertEqual(self.read("advanced-page.damaged.json"), again)
        # A good file is replaced and nothing is put beside it.
        advpage.save(self.cfg, copy.deepcopy(USED))
        self.assertEqual(self.read("advanced-page.damaged.json"), again)
        self.assertEqual(advpage.load(self.cfg)["settings"], USED)


if __name__ == "__main__":
    unittest.main()
