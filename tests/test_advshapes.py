# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The Advanced tab's routes answer with the keys of their examples (tests/fixtures/advanced/examples/*.json).

The page's tests and the people who build the page read those files, so an answer must not drift away from them.
Every question of tests/fixtures/advanced/make_examples.py is asked through Api.handle on the maker's two small
runs, once for the whole file, and the keys of each answer are held against its example, two levels deep: the
answer's own keys, and the keys of every object and of every list of objects in it. Values are not compared.

A route that does not answer 200 is skipped, with the answer's own sentence, while a module that answers it is not
built yet (it says STUB = True); once all are built, that is a failure.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import importlib.util
import json
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(TESTS, "fixtures", "advanced", "examples")


def load_tool():
    """tests/fixtures/advanced/make_examples.py as a module."""
    if "rbench_advanced_examples" in sys.modules:
        return sys.modules["rbench_advanced_examples"]
    spec = importlib.util.spec_from_file_location(
        "rbench_advanced_examples", os.path.join(TESTS, "fixtures", "advanced", "make_examples.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["rbench_advanced_examples"] = module
    spec.loader.exec_module(module)
    return module


def example(name):
    with open(os.path.join(EXAMPLES, name + ".json"), "rb") as handle:
        return json.loads(handle.read().decode("utf-8"))


def _objects(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def key_differences(wanted, found, depth=2, where="the answer"):
    """Sentences on where the keys of `found` differ from those of `wanted`, `depth` levels of objects deep. A
    list of objects counts as one object with the keys of all its items. Where one side holds nothing yet (null,
    an empty object, an empty list) there is nothing to compare."""
    if depth == 0 or wanted in (None, {}, []) or found in (None, {}, []):
        return []
    if _objects(wanted) or _objects(found):
        if not (_objects(wanted) and _objects(found)):
            return ["%s: a list of objects on one side only" % where]
        wanted = {key: None for item in _objects(wanted) for key in item}
        found = {key: None for item in _objects(found) for key in item}
        where += "[]"
        deeper = False
    elif isinstance(wanted, dict) != isinstance(found, dict):
        return ["%s: an object on one side only" % where]
    elif not isinstance(wanted, dict):
        return []
    else:
        deeper = True
    out = []
    missing, extra = sorted(set(wanted) - set(found)), sorted(set(found) - set(wanted))
    if missing:
        out.append("%s lacks %s" % (where, ", ".join(missing)))
    if extra:
        out.append("%s has %s, which the example does not have" % (where, ", ".join(extra)))
    if deeper:
        for key in wanted:
            if key in found:
                out += key_differences(wanted[key], found[key], depth - 1, "%s.%s" % (where, key))
    return out


class Shapes(unittest.TestCase):
    """One session for the file: every question is asked once, in the tool's order."""

    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()
        cls.asked = cls.tool.answers()

    def check(self, route):
        asked = [item for item in self.asked if item[0] == route]
        self.assertTrue(asked, "no question for the route %s" % route)
        skipped = []
        for _route, modules, name, request, status, answer in asked:
            with self.subTest(example=name):
                wanted = example(name)
                waiting = self.tool.stubs(modules)
                if not waiting:
                    # Every module of the route is built, so its examples were made by the tool, from this question.
                    self.assertEqual(wanted["request"], request, "run make_examples.py for the route %s" % route)
                if status != 200:
                    sentence = answer.get("error", {}).get("message") if isinstance(answer, dict) else answer
                    self.assertTrue(waiting, "%s answered %s: %s" % (name, status, sentence))
                    skipped.append("%s: %s (not built yet: %s)" % (name, sentence, ", ".join(waiting)))
                    continue
                self.assertEqual(key_differences(wanted["answer"], answer), [], name)
        if skipped:
            self.skipTest("; ".join(skipped))

    def test_columns(self):
        self.check("columns")

    def test_table(self):
        self.check("table")

    def test_read(self):
        self.check("read")

    def test_run(self):
        self.check("run")

    def test_candles(self):
        self.check("candles")

    def test_frames(self):
        self.check("frames")

    def test_marks(self):
        self.check("marks")

    def test_overlay(self):
        self.check("overlay")

    def test_page(self):
        self.check("page")

    def test_live(self):
        self.check("live")

    def test_every_route_has_a_test_here(self):
        tested = sorted(name[5:] for name in dir(self) if name.startswith("test_") and name[5:] in
                        self.tool.route_names())
        self.assertEqual(tested, sorted(self.tool.route_names()))
        from rbench import api
        advanced = sorted({pattern for _method, pattern, _name in api.ROUTES if pattern.startswith("/api/advanced/")})
        asked = sorted({request["path"].replace(self.tool.NEW, "<id>") for _r, _m, _n, request, _s, _a in self.asked})
        self.assertEqual(asked, advanced, "every route of the Advanced tab is asked")


class Files(unittest.TestCase):
    def setUp(self):
        self.tool = load_tool()

    def test_the_examples_are_the_tools_and_the_three_made_by_hand(self):
        named = [name for _route, _modules, examples in self.tool.ROUTES for name, *_ in examples]
        self.assertEqual(len(named), len(set(named)), "no example twice")
        self.assertEqual(sorted(name + ".json" for name in named + list(self.tool.HAND_MADE)),
                         sorted(os.listdir(EXAMPLES)))
        self.assertEqual(len(os.listdir(EXAMPLES)), 20)

    def test_every_example_is_a_question_with_its_answer(self):
        for file_name in sorted(os.listdir(EXAMPLES)):
            with self.subTest(file=file_name):
                found = example(file_name[:-5])
                self.assertEqual(sorted(found), ["answer", "request", "status"])
                self.assertEqual(sorted(found["request"]), ["body", "method", "path", "query"])
                self.assertEqual(found["status"], 200)
                self.assertIsInstance(found["answer"], dict)
                self.assertTrue(found["request"]["path"].startswith("/api/advanced/"))
                with open(os.path.join(EXAMPLES, file_name), "rb") as handle:
                    data = handle.read()
                self.assertNotIn(b"\r", data)
                self.assertTrue(data.endswith(b"}\n"))
                data.decode("ascii")

    def test_the_files_form_reads_back(self):
        value = {"a": [1.5, None, True, "text \u00e9"], "long": list(range(80)), "deep": {"rows": [
            {"key": "k%d" % number, "cells": [number, number / 7.0, "x" * 30]} for number in range(12)]}, "empty": {},
            "none": []}
        text = self.tool.text_of(value)
        self.assertEqual(json.loads(text), value)
        self.assertLessEqual(max(len(line) for line in text.split("\n")), 120)

    def test_what_key_differences_sees(self):
        wanted = {"schema": "s", "rows": [{"key": 1, "cells": []}, {"key": 2, "change": {"word": "faster"}}],
                  "index": {"runs": 2, "problem": None}, "base": {"kind": "run"}, "notes": []}
        same = {"schema": "t", "rows": [{"key": 9, "cells": [1], "change": None}],
                "index": {"runs": 0, "problem": "a sentence"}, "base": None, "notes": ["a note"]}
        self.assertEqual(key_differences(wanted, same), [])
        self.assertEqual(key_differences(wanted, dict(same, extra=1)),
                         ["the answer has extra, which the example does not have"])
        self.assertEqual(key_differences(wanted, {key: same[key] for key in same if key != "notes"}),
                         ["the answer lacks notes"])
        self.assertEqual(key_differences(wanted, dict(same, index={"runs": 1})), ["the answer.index lacks problem"])
        self.assertEqual(key_differences(wanted, dict(same, rows=[{"key": 1, "cells": [], "more": 1}])),
                         ["the answer.rows[] lacks change",
                          "the answer.rows[] has more, which the example does not have"])
        self.assertEqual(key_differences(wanted, dict(same, index="text")),
                         ["the answer.index: an object on one side only"])
        # Two levels and no deeper: what a change holds is the third.
        deeper = dict(same, rows=[{"key": 1, "cells": [], "change": {"other": 1}}])
        self.assertEqual(key_differences(wanted, deeper), [])


if __name__ == "__main__":
    unittest.main()
