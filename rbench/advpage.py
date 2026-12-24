# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The Advanced tab's own settings: columns, sorting, filters, filter sets, the chart, watched runs, the base, the
layout, the colours of a change and the two switches of the live view, kept in <data root>\advanced-page.json.

This file is the settings' place, with its final names, the first state of the page (defaults) and nothing that
reads or writes the file: the settings are not built yet (STUB below says so). Standard library only.
"""

# The settings are not built: load() always gives the first state and nothing can be saved. The package that
# builds them takes this line out.
STUB = True

SCHEMA = "rbench-advanced-page-1"
FILE_NAME = "advanced-page.json"
NOT_BUILT = "the page's settings cannot be saved by this build of rbench"


class ConfigError(ValueError):
    """A settings document that is not kept (api.translate answers 400 by the class's name)."""


def defaults():
    """The page's first state. Empty columns mean the columns shown at first, an empty sort newest first, no base
    "the build before". Python holds the ids of chart, layout and colours as text it does not understand: they
    stand here once so that the page needs no second list."""
    return {"schema": SCHEMA,
            "table": {"rows": "runs", "columns": [], "sort": [], "filters": [], "q": ""},
            "screens": [],
            "chart": {"type": "candles", "scale": "usual", "scope": "zone", "step_s": None, "panes": ["stutters"],
                      "marks": []},
            "watch": [],
            "base": None,
            "layout": {"panes": [{"id": "chart", "size": None, "open": True},
                                 {"id": "table", "size": None, "open": True}]},
            "colours": {"change": "blue-orange"},
            "live": {"open_on_start": False, "measured": False}}


def checked(document):
    """The document as it is saved; ConfigError names every problem at once."""
    raise ConfigError(NOT_BUILT)


def load(cfg):
    """{"settings", "problem", "saved"}: the kept document, else the first state. Never raises."""
    return {"settings": defaults(), "problem": None, "saved": False}


def save(cfg, document):
    """Check the document and write the file; what was saved."""
    raise ConfigError(NOT_BUILT)
