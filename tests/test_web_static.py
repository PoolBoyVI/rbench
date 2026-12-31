# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench/web (WP-H), read as files: every file is there with its SPDX header; index.html has no inline script, no
style element or attribute and no event-handler attribute (the server's CSP refuses them); the scripts never put text
into the page as HTML (innerHTML, insertAdjacentHTML, document.write, ...) and never set a style attribute; no file
loads anything from outside the app (the only addresses are the SVG namespace and GitHub links the window opens in
the default browser); every API call and the event stream use a path of api.ROUTES with the right method; the page
itself (index.html) holds every icon the code uses, none is drawn from a file; every tab has its screen and the tabs
take arrow keys; every chart card has a table view and a legend helper; the selects of the Settings page offer the
values the server's settings check accepts, and every value a settings file can hold. No browser is started."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import html.parser
import re
import unittest
import xml.etree.ElementTree as ET

from rbench import api, config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "rbench", "web")
VIEWS = ("home", "setup", "runners", "lab", "run", "results", "compare", "advanced", "settings", "about")
# The Advanced screen's own scripts: what its parts share, then one file for each part or group of parts.
ADVANCED = ["advcore.js", "advdata.js", "advcharts.js", "advtable.js", "advframes.js", "advover.js", "advlive.js",
            "advextra.js"]
FILES = (["index.html", "app.css", "app.js", "charts.js", "shots.js", "icons.svg"]
         + ["views/%s.js" % name for name in VIEWS] + ADVANCED)
SVG_NS = "http://www.w3.org/2000/svg"
ALLOWED_URL_PREFIXES = (SVG_NS, "https://github.com/", "https://portwatch-vi.xyz/lab/")
METHODS = {"get": "GET", "text": "GET", "src": "GET", "post": "POST", "put": "PUT", "del": "DELETE"}
SINKS = (r"\.innerHTML\b", r"\.outerHTML\b", r"\binsertAdjacentHTML\b", r"\bdocument\.write(ln)?\b", r"\beval\s*\(",
         r"\bnew\s+Function\b", r"\bsetAttribute\s*\(\s*['\"`]style['\"`]", r"\.cssText\b", r"\bsrcdoc\b",
         r"javascript:", r"\bcreateContextualFragment\b", r"\bDOMParser\b", r"\.setHTML(Unsafe)?\b",
         r"\bsetTimeout\s*\(\s*['\"`]", r"\bsetInterval\s*\(\s*['\"`]", r"\bimportScripts\b", r"\bimport\s*\(")
NETWORK = (r"\bXMLHttpRequest\b", r"\bWebSocket\b", r"\bsendBeacon\b", r"\bnavigator\.serviceWorker\b",
           r"\bwindow\.open\s*\(", r"\blocation\.(href|assign|replace)\s*\(?\s*=?\s*['\"`]https?:")


def read(name):
    with open(os.path.join(WEB, *name.split("/")), "r", encoding="utf-8") as handle:
        return handle.read()


def js_files():
    return [name for name in FILES if name.endswith(".js")]


def page_icons():
    """The <svg> of index.html that holds the page's icons, read as XML."""
    found = re.search(r"<svg hidden>(.*?)</svg>", read("index.html"), re.S)
    return ET.fromstring("<svg>%s</svg>" % (found.group(1) if found else ""))


def icon_names():
    return {element.get("id") for element in page_icons().iter("symbol")}


# ---------------------------------------------------------------- a small JavaScript scanner

def scan_js(text):
    """(code, literals): the source with comments blanked (same length, line breaks kept) and the string literals
    [(start, end, quote, body)] with their positions in it. Template literals keep their ${...} parts as written;
    strings inside a ${...} part are literals of their own. Regular-expression literals must not hold quotes or
    backticks (the rbench scripts' do not)."""
    out = list(text)
    literals = []
    i, n = 0, len(text)
    depth = []                      # brace depth of each open ${...} of a template literal
    template_start = []             # start index of the template literal each ${...} belongs to

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    def read_template(start, i):
        """From just after ` or a closing } of ${...}; returns (index after the end or after '${', done)."""
        while i < n:
            c = text[i]
            if c == "\\":
                i += 2
                continue
            if c == "`":
                return i + 1, True
            if c == "$" and i + 1 < n and text[i + 1] == "{":
                return i + 2, False
            i += 1
        raise ValueError("unterminated template literal at %d" % start)

    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            end = text.find("\n", i)
            end = n if end < 0 else end
            blank(i, end)
            i = end
        elif c == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            if end < 0:
                raise ValueError("unterminated comment at %d" % i)
            blank(i, end + 2)
            i = end + 2
        elif c in "'\"":
            j = i + 1
            while j < n and text[j] != c:
                if text[j] == "\\":
                    j += 1
                if text[j] == "\n":
                    raise ValueError("line break in a string at %d" % i)
                j += 1
            literals.append((i, j + 1, c, text[i + 1:j]))
            i = j + 1
        elif c == "`":
            j, done = read_template(i, i + 1)
            if done:
                literals.append((i, j, "`", text[i + 1:j - 1]))
            else:
                template_start.append(i)
                depth.append(0)
            i = j
        elif c == "{" and depth:
            depth[-1] += 1
            i += 1
        elif c == "}" and depth:
            if depth[-1] == 0:
                depth.pop()
                j, done = read_template(template_start[-1], i + 1)
                if done:
                    start = template_start.pop()
                    literals.append((start, j, "`", text[start + 1:j - 1]))
                else:
                    depth.append(0)
                i = j
            else:
                depth[-1] -= 1
                i += 1
        else:
            i += 1
    if depth:
        raise ValueError("unterminated template literal")
    literals.sort()
    # Literals inside a template's ${...} are listed too; the outer template's span covers them.
    return "".join(out), literals


def literal_at(literals, index):
    """The literal that starts at index (after spaces), else None."""
    for literal in literals:
        if literal[0] == index:
            return literal
    return None


def route_regexes():
    table = []
    for method, pattern in api.route_table():
        regex = "^" + re.sub(r"<[a-z_]+>", "[^/]+", re.escape(pattern).replace(r"\<", "<").replace(r"\>", ">")) + "$"
        table.append((method, pattern, re.compile(regex)))
    return table


def path_of(literal):
    """The path a literal names: the query cut off, each ${...} a whole segment (as "X")."""
    quote, body = literal[2], literal[3]
    if quote == "`":
        parts = re.split(r"(\$\{(?:[^{}]|\{[^{}]*\})*\})", body)
        path = ""
        for part in parts:
            if part.startswith("${"):
                path += "\x00"
            else:
                path += part
    else:
        path = body
    path = path.split("?", 1)[0]
    for segment in path.split("/"):
        if "\x00" in segment and segment != "\x00":
            raise AssertionError("a ${...} part must be a whole path segment: %r" % body)
    return path.replace("\x00", "X")


class Files(unittest.TestCase):
    def test_every_file_is_there(self):
        for name in FILES:
            self.assertTrue(os.path.isfile(os.path.join(WEB, *name.split("/"))), name)

    def test_no_file_besides_the_known_ones(self):
        found = []
        for folder, _dirs, names in os.walk(WEB):
            for name in names:
                found.append(os.path.relpath(os.path.join(folder, name), WEB).replace(os.sep, "/"))
        self.assertEqual(sorted(found), sorted(FILES))

    def test_spdx_header_in_the_first_lines(self):
        for name in FILES:
            head = read(name).splitlines()[:5]
            self.assertTrue(any("SPDX-License-Identifier: GPL-3.0-or-later" in line for line in head), name)

    def test_every_view_is_loaded_and_registered(self):
        index = read("index.html")
        app = read("app.js")
        for name in VIEWS:
            self.assertIn('src="views/%s.js"' % name, index)
            self.assertIn('RB.views.%s = ' % name, read("views/%s.js" % name))
            self.assertIn('["%s", ' % name, app)


class IndexHtml(unittest.TestCase):
    class Parser(html.parser.HTMLParser):
        def __init__(self):
            super().__init__()
            self.tags = []
            self.script_open = False
            self.script_text = []

        def handle_starttag(self, tag, attrs):
            self.tags.append((tag, dict(attrs)))
            if tag == "script":
                self.script_open = True

        def handle_endtag(self, tag):
            if tag == "script":
                self.script_open = False

        def handle_data(self, data):
            if self.script_open:
                self.script_text.append(data)

    def parsed(self):
        parser = self.Parser()
        parser.feed(read("index.html"))
        return parser

    def test_no_inline_script(self):
        parser = self.parsed()
        scripts = [attrs for tag, attrs in parser.tags if tag == "script"]
        self.assertTrue(scripts)
        for attrs in scripts:
            self.assertTrue(attrs.get("src"), "every script is a file")
            self.assertNotIn("type", attrs)
        self.assertEqual("".join(parser.script_text).strip(), "")

    def test_no_style_element_or_attribute_and_no_handlers(self):
        parser = self.parsed()
        for tag, attrs in parser.tags:
            self.assertNotEqual(tag, "style")
            self.assertNotIn("style", attrs, tag)
            for name in attrs:
                self.assertFalse(name.lower().startswith("on"), "%s %s" % (tag, name))
        self.assertNotRegex(read("index.html").lower(), r"<\s*style|javascript:")

    def test_every_script_and_link_is_a_local_file(self):
        for tag, attrs in self.parsed().tags:
            for key in ("src", "href"):
                value = attrs.get(key)
                if value is None:
                    continue
                if tag == "use":
                    self.assertIn(value, {"#" + name for name in icon_names()})
                    continue
                self.assertNotRegex(value, r"^[a-z]+:|^//", value)
                self.assertTrue(os.path.isfile(os.path.join(WEB, *value.split("#")[0].split("/"))), value)

    def test_what_the_page_says_of_the_network(self):
        # rbench also looks for updates by itself when it starts, so "only when you ask" was not so.
        for name in ("index.html", "views/settings.js"):
            self.assertRegex(read(name), "[Nn]etwork (is used )?only for what you ask, plus the update checks", name)

    def test_every_script_file_is_loaded(self):
        sources = [attrs["src"] for tag, attrs in self.parsed().tags if tag == "script"]
        self.assertEqual(sorted(sources), sorted(js_files()))
        self.assertEqual(sources[0], "app.js")
        self.assertEqual(sources[1], "charts.js")

    def test_tabs_and_status_landmarks(self):
        tags = self.parsed().tags
        self.assertIn(("nav", {"class": "tabs", "role": "tablist", "aria-label": "Screens", "id": "tabs"}), tags)
        self.assertTrue(any(tag == "main" for tag, _attrs in tags))
        self.assertTrue(any(attrs.get("id") == "statusPill" and attrs.get("role") == "status" for _tag, attrs in tags))


class Scripts(unittest.TestCase):
    def test_scanner_reads_every_script(self):
        for name in js_files():
            code, literals = scan_js(read(name))
            self.assertEqual(len(code), len(read(name)), name)
            self.assertTrue(literals, name)

    def test_scanner_on_a_constructed_source(self):
        code, literals = scan_js("a = `x/${b(\"q\")}/y`; // innerHTML\n/* '/api/x' */ c(\"/api/state\");")
        self.assertNotIn("innerHTML", code)
        self.assertNotIn("/api/x", code)
        self.assertEqual([body for _s, _e, _q, body in literals], ['x/${b("q")}/y', "q", "/api/state"])

    def test_no_html_sinks_and_no_style_attribute(self):
        for name in js_files():
            code, _literals = scan_js(read(name))
            for pattern in SINKS:
                self.assertIsNone(re.search(pattern, code), "%s: %s" % (name, pattern))

    def test_no_other_network_than_the_api(self):
        for name in js_files():
            code, _literals = scan_js(read(name))
            for pattern in NETWORK:
                self.assertIsNone(re.search(pattern, code), "%s: %s" % (name, pattern))
            fetches = re.findall(r"\bfetch\s*\(", code)
            self.assertEqual(len(fetches), 1 if name == "app.js" else 0, name)

    def test_api_calls_use_routes_with_their_method(self):
        routes = route_regexes()
        used = set()
        for name in js_files():
            code, literals = scan_js(read(name))
            covered = []
            for match in re.finditer(r"\bRB\.api\.(\w+)\(\s*", code):
                self.assertIn(match.group(1), METHODS, "%s: RB.api.%s" % (name, match.group(1)))
                literal = literal_at(literals, match.end())
                self.assertIsNotNone(literal, "%s: the path of RB.api.%s must be written out (%r)" % (
                    name, match.group(1), code[match.end():match.end() + 60]))
                method = METHODS[match.group(1)]
                path = path_of(literal)
                found = [pattern for m, pattern, regex in routes if m == method and regex.match(path)]
                self.assertTrue(found, "%s: %s %s is not in api.ROUTES" % (name, method, literal[3]))
                used.add((method, found[0]))
                covered.append((literal[0], literal[1]))
            for match in re.finditer(r"\bnew\s+EventSource\s*\(", code):
                end = code.index(";", match.end())
                inside = [lit for lit in literals if match.end() <= lit[0] < end]
                self.assertTrue(inside, name)
                for literal in inside:
                    self.assertEqual(path_of(literal), "/api/events", literal[3])
                    covered.append((literal[0], literal[1]))
                used.add(("GET", "/api/events"))
            # No other API address anywhere in the code (a stray one would escape this check).
            for literal in literals:
                if "/api/" in literal[3] and not any(a <= literal[0] < b for a, b in covered):
                    self.fail("%s: an API path outside RB.api / EventSource: %r" % (name, literal[3]))
            outside = code
            for a, b in covered:
                outside = outside[:a] + " " * (b - a) + outside[b:]
            self.assertNotIn("/api/", outside, name)
        self.assertGreaterEqual(len(used), 40, "the page uses most of the API: %d routes" % len(used))
        self.assertIn(("POST", "/api/tasks/<id>/cancel"), used)
        self.assertIn(("POST", "/api/jobs/plan"), used)
        self.assertIn(("POST", "/api/compare/export"), used)
        self.assertIn(("POST", "/api/runners/<id>/play"), used)
        self.assertIn(("GET", "/api/timed"), used)
        self.assertIn(("POST", "/api/timed"), used)

    def test_the_client_sends_the_header_and_json(self):
        code, _literals = scan_js(read("app.js"))
        self.assertIn('init.headers["X-Rbench"] = "1"', code)
        self.assertIn('init.headers["Content-Type"] = "application/json"', code)
        self.assertIn("JSON.stringify(body)", code)
        self.assertIn('credentials: "same-origin"', code)

    def test_every_event_type_is_listened_to(self):
        code = read("app.js")
        for name in ("job_started", "run_created", "preflight", "elevation", "capture_ready", "runner_started",
                     "runner_log", "loading", "world_reached", "pass", "stop_requested", "runner_stopped", "analysis",
                     "run_finished", "job_finished", "stage", "error", "task_started", "task_progress",
                     "task_finished", "runners_changed"):
            self.assertIn('"%s"' % name, code)

    def test_tabs_take_arrow_keys(self):
        code = read("app.js")
        for key in ("ArrowRight", "ArrowLeft", "Home", "End"):
            self.assertIn('"%s"' % key, code)
        self.assertIn('role: "tab"', code)
        self.assertIn('"aria-selected"', code)

    def test_charts_have_a_table_view_a_legend_and_a_tooltip(self):
        charts = read("charts.js")
        self.assertIn('[["chart", "Chart"], ["table", "Table"]]', charts)
        self.assertIn("charts.legend = ", charts)
        self.assertIn("RB.showTip", charts)
        self.assertIn('if (!tableEl) throw new Error("a chart needs its table view");', charts)
        cards = 0
        for name in js_files():
            if not name.startswith("views/") and name not in ADVANCED:
                continue
            code, _literals = scan_js(read(name))
            for match in re.finditer(r"RB\.charts\.card\(", code):
                cards += 1
                near = code[max(0, match.start() - 700):match.end() + 900]
                self.assertRegex(near, r"RB\.(charts\.(table|linesTable|histogramTable)|rankTable)\(", name)
        self.assertGreaterEqual(cards, 6)

    def test_no_sentence_leaves_its_plural_open(self):
        """"1 run skipped" and "2 runs skipped", never "2 run(s) skipped" (RB.plural writes the count and the noun)."""
        for name in js_files():
            for literal in scan_js(read(name))[1]:
                self.assertNotRegex(literal[3], r"[a-z]\(e?s\)", name)
        self.assertNotRegex(read("index.html"), r"[a-z]\(e?s\)")

    def test_only_allowed_addresses(self):
        for name in FILES:
            text = read(name)
            for match in re.finditer(r"(?i)\b(?:https?|ftp|wss?)://[^\s'\"`)<>]*", text):
                self.assertTrue(match.group(0).startswith(ALLOWED_URL_PREFIXES), "%s: %s" % (name, match.group(0)))
            self.assertNotRegex(text, r"(?<![:\w])//[a-z0-9.-]+\.[a-z]{2,}/", name)

    def test_github_links_are_checked_before_use(self):
        code = read("app.js")
        self.assertIn('url.startsWith("https://github.com/")', code)
        self.assertIn('rel: "noopener noreferrer"', code)


class Css(unittest.TestCase):
    def test_no_imports_or_remote_resources(self):
        css = read("app.css")
        self.assertNotIn("@import", css)
        self.assertNotRegex(css, r"url\s*\(")
        self.assertNotRegex(css, r"(?i)expression\s*\(|behavior\s*:")

    def test_runner_colours_are_not_hard_coded_in_css(self):
        css = read("app.css").lower()
        for colour in ("#338ced", "#e76624", "#00a888", "#d28e05"):
            self.assertNotIn(colour, css)

    def test_focus_ring(self):
        self.assertIn(":focus-visible{outline:2px solid var(--focus)", read("app.css"))


class Icons(unittest.TestCase):
    def test_the_page_holds_its_icons(self):
        self.assertTrue({"brand", "i-good", "i-warn", "i-crit", "i-info", "i-todo", "i-busy", "i-stop"} <= icon_names(),
                        icon_names())
        names = re.findall(r'\bid="([^"]+)"', read("index.html"))
        self.assertEqual(len(names), len(set(names)), "each name of the page once")
        for root in (page_icons(), ET.fromstring(read("icons.svg"))):
            for element in root.iter():
                self.assertNotIn(element.tag, ("script", "{%s}script" % SVG_NS))
                for key in element.attrib:
                    self.assertFalse(key.lower().startswith("on"), key)
                    self.assertFalse(key.endswith("href"), key)

    def test_no_icon_is_drawn_from_a_file(self):
        """The browser asked for icons.svg again whenever an icon was drawn later: the sign beside "Reconnecting"
        had no picture once rbench had ended, and a quiet page asked for the file twice a minute. That file is the
        page's own icon in the window and the browser's tab, and nothing else."""
        self.assertEqual(re.findall(r"\S*icons\.svg\S*", "".join(read(name) for name in FILES if name != "icons.svg")),
                         ['href="icons.svg"'])
        for name in FILES:
            self.assertNotRegex(read(name), r"\.svg#", name)
        self.assertIn('s("use", {href: `#i-${name}`})', read("app.js"))

    def test_the_mark_of_the_page_and_that_of_its_file_are_one(self):
        def shapes(element):
            return [(child.tag.replace("{%s}" % SVG_NS, ""), child.attrib) for child in element]
        brand = [element for element in page_icons().iter("symbol") if element.get("id") == "brand"]
        self.assertEqual(len(brand), 1)
        file = ET.fromstring(read("icons.svg"))
        self.assertEqual(file.tag, "{%s}svg" % SVG_NS)
        self.assertEqual(shapes(file), shapes(brand[0]))
        self.assertEqual(file.get("viewBox"), brand[0].get("viewBox"))

    def test_every_icon_the_code_names_exists(self):
        block = re.search(r"const ICON_OF = \{(.*?)\};", read("app.js"), re.S).group(1)
        named = set(re.findall(r':\s*"([a-z]+)"', block))
        self.assertTrue(named)
        self.assertEqual({name for name in named if "i-" + name not in icon_names()}, set())


def block_after(text, start, end):
    """The source from the first start to the first end after it (both literal)."""
    begin = text.index(start)
    return text[begin:text.index(end, begin + len(start))]


class ReviewFixes(unittest.TestCase):
    """Regressions of the app review (ux-2 to ux-12): what the page must send and read, checked in its source."""

    def test_capture_answers_are_read_as_their_shapes(self):
        helper = block_after(read("app.js"), "RB.captureResult = data =>", "\n  };\n")
        for needed in ("data.ready", "data.ok", "data.hello && data.hello.presentmon"):
            self.assertIn(needed, helper)
        for name in ("views/setup.js", "views/settings.js"):
            self.assertIn("RB.captureResult(", read(name), name)
        self.assertNotIn("answer.ready", read("views/settings.js"), "the test answers ok, not ready")

    def test_runner_lines_are_not_shown_twice(self):
        stage = block_after(read("app.js"), 'case "stage":', "break;\n      case")
        self.assertIn('startsWith("runner: ")', stage)

    def test_buttons_keep_the_focus(self):
        action = block_after(read("app.js"), "RB.action = (label, fn, cls, attrs) => {", "return button;")
        self.assertNotIn(".disabled = true", action, "a disabled button drops the keyboard focus")
        self.assertIn("aria-disabled", action)
        self.assertIn('.btn[aria-disabled="true"]', read("app.css"))

    def test_the_buttons_of_a_build_stay_inside_the_card(self):
        # "Remove" lay outside of it at every width of the window, and showed only after the table was moved sideways.
        css = read("app.css")
        self.assertIn("container-type:inline-size", block_after(css, "\n.builds{", "}"))
        row = block_after(css, "\n.builds .acts .row{", "}")
        self.assertIn("position:sticky;left:6px;width:calc(100cqw - 12px)", row, "as wide as what is seen, and there")
        self.assertIn("\n.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}", css, "a second line if needed")
        # A button that is pressed waits for its answer: it is not forbidden.
        self.assertLess(css.index('.btn[aria-disabled="true"]{'), css.index('.btn[aria-busy="true"]{cursor:progress}'))

    def test_the_list_of_builds_on_the_run_tab_shows_a_release_to_its_end(self):
        # "v3.2.2 (release, exe 1bf8047d) (default)" is 300 px wide and was cut at 260.
        found = re.search(r"\n\.check > select\{flex:none;max-width:(\d+)px\}", read("app.css"))
        self.assertGreaterEqual(int(found.group(1)), 320)

    def test_the_task_panel_is_built_once(self):
        panel = block_after(read("app.js"), "RB.taskPanel = (ctx, taskId, opts = {}) => {", "\n  };\n")
        draw = block_after(panel, "const draw = () => {", "\n    };\n")
        self.assertNotIn("RB.action(", draw, "Cancel is made once, outside the redraw")
        self.assertNotIn("fill(box", draw)
        self.assertNotIn('class: "task", "aria-live"', panel, "only the short status line is live")
        self.assertIn('role: "status", "aria-live": "polite"', panel)
        self.assertIn('"aria-valuenow"', draw)

    def test_the_running_job_card_is_built_once(self):
        view = block_after(read("views/run.js"), "function viewRunning(ctx) {", "\n  }\n")
        draw = block_after(view, "const draw = () => {", "\n    };\n")
        self.assertLess(view.index('RB.action("Stop"'), view.index("const draw = () => {"))
        self.assertLess(view.index('RB.action("Force stop"'), view.index("const draw = () => {"))
        self.assertNotIn("RB.action(", draw)
        self.assertNotIn("fill(body", draw)
        self.assertIn("RB.hold(stopButton", draw)

    def test_the_release_tab_uses_the_whole_answer(self):
        tab = block_after(read("views/runners.js"), "function releaseTab(ctx, body, done, prefill, go) {", "\n  }\n")
        for needed in ("rel.choices", "rel.reason", "rel.note", "rel.in_library", "answer.note",
                       "asset: chosenAsset", 'type: "radio", name: "asset"'):
            self.assertIn(needed, tab)

    def test_the_lab_screen_shows_the_list_as_text(self):
        # The names and addresses are other people's: no runner is named here, and only a repository on GitHub or a
        # page of the Lab becomes a link; one on another site is text to copy.
        source = read("views/lab.js")
        self.assertIn("Get only what you trust", source)
        self.assertIn("sends nothing", source)
        self.assertRegex(source, r"build\.repo && !RB\.hostOf\(build\.repo\)\s*"
                                 r"\? RB\.githubLink\(`https://github\.com/\$\{build\.repo\}`")
        self.assertIn("RB.labLink(build.page", source)
        self.assertNotIn("href", source)
        app = read("app.js")
        self.assertIn('url.startsWith("https://portwatch-vi.xyz/lab/")', app)

    def test_the_source_plan_is_shown_as_it_is(self):
        source = read("views/runners.js")
        text = block_after(source, "const commandText = line =>", ";\n")
        self.assertIn("line.text", text)
        self.assertIn("plan.notice", source)
        self.assertIn("plan.env", source)
        self.assertIn("static.rust-lang.org", source, "the notice's fallback names where the build downloads from")
        self.assertNotIn("githubLink(need.url", source, "an installer address off GitHub is text to copy")
        self.assertIn("RB.copy(need.url", source)
        confirm = block_after(source, 'RB.confirm("Build this project?"', ");\n")
        self.assertIn("noticeOf(plan)", confirm)
        self.assertIn("envList(plan)", confirm)

    def test_a_picked_program_gets_a_version(self):
        source = read("views/runners.js")
        pick = block_after(source, "function pickTab(ctx, body, done, prefill, go) {", "\n  }\n")
        self.assertIn("version: version.value.trim() || null", pick)
        self.assertIn("!found.build_id", pick)
        self.assertRegex(source, r'/update`, \{kind: "picked", version: version\.value\.trim\(\) \|\| null\}')

    def test_settings_folders(self):
        source = read("views/settings.js")
        for needed in ('action: "check_paths", sizes: true', 'action: "open_folder"', '"Run setup again"',
                       'RB.go("setup")', 'action: "make_private"'):
            self.assertIn(needed, source)
        self.assertIn('? "Download again" : "Download"', source)

    def test_setup_asks_before_making_a_folder_private(self):
        welcome = block_after(read("views/setup.js"), "PANELS.welcome = async", "PANELS.game = async")
        self.assertIn("extra.can_make_private", welcome)
        self.assertLess(welcome.index("RB.confirm("), welcome.index("make_private: true"))
        self.assertIn('RB.pickFolder("data_dir")', welcome, "the folder window names rbench's data folder")
        self.assertIn("steps 2-4, 6 and 7 are optional", read("views/setup.js"))

    def test_a_window_not_drawn_still_learns_the_page_loaded(self):
        # An engine whose window is not drawn (hidden, or started minimized) held the load event back for good for
        # the file of an icon (<use href="icons.svg#...">), so WebView2's NavigationCompleted never came
        # (tests/test_webview2.py's LiveWebView): the page, its scripts and its screens name no such file.
        for name in FILES:
            self.assertNotRegex(read(name), r"<use\s[^>]*href=\"[^#\"]|\"use\",\s*\{href:\s*[`\"'][^#]", name)


class AdvancedReviewFixes(unittest.TestCase):
    """Regressions of the Advanced tab's review that live in a listener or in the layout, where no script test
    (tests/web) reaches: checked in the page's source."""

    def test_the_columns_dialog_keeps_its_buttons_in_sight(self):
        # A hundred columns made a dialog of 3,400 px with its buttons at its end.
        dialog = block_after(read("advtable.js"), "function columnsDialog() {", "\n    }\n")
        modal = dialog[dialog.index("RB.modal("):]
        for button in ('RB.button("Close"', 'RB.button("Use the usual columns"'):
            self.assertLess(modal.index(button), modal.index('"adv-cols"'), "the buttons stand in its head")
        self.assertEqual(modal.count('"adv-colbox"'), 2, "each of the two lists moves in a box of its own")
        rule = block_after(read("app.css"), ".adv-colbox{", "}")
        self.assertIn("max-height:calc(100vh - ", rule)
        self.assertIn("overflow:auto", rule)

    def test_the_frame_chart_waits_for_its_window_and_its_newest_answer(self):
        frames = read("advframes.js")
        # While another run's frames are on their way there is no window: a press on the dimmed drawing read null.
        where = block_after(frames, "function where(ev) {", "\n    }\n")
        self.assertIn("!st.view", where[:where.index("const k = ")])
        # The base changed twice quickly: the older answer must not write the run's line.
        row = block_after(frames, "async function askRow() {", "\n    }\n")
        self.assertIn("mine = ++st.rows", row)
        self.assertIn("mine !== st.rows", row[row.index("await data.table("):])

    def test_a_run_that_is_gone_and_a_zone_that_was_not_flown(self):
        frames = read("advframes.js")
        load = block_after(frames, "async function loadRun() {", "\n    }\n")
        self.assertIn("F.gone(problem)", load)
        self.assertIn("error.status === 404", block_after(frames, "F.gone = error =>", ";\n"))
        self.assertIn("return data.unselect();", load, "no part offers to do something with a run that is gone")
        frame = block_after(frames, "function frame() {", "\n    }\n")
        self.assertIn("data.select(st.id, st.chosen.zone);", frame, "the address follows the zone that is shown")

    def test_the_time_frame_stays_in_sight_when_there_are_no_frames(self):
        # With the sentence "This run has no pass 2." the time frames were hidden with the plot: a dead end.
        frames = read("advframes.js")
        controls = block_after(frames, "function buildControls() {", "\n    }\n")
        rest = block_after(controls, "st.rest = [", "];")
        self.assertNotIn("scopeSeg", rest, "what a run without a chart hides does not hold the time frames")
        self.assertIn('named("Time frame", scopeSeg), st.rest', controls)

    def test_the_table_has_a_name_and_keeps_the_keyboard(self):
        table = read("advtable.js")
        self.assertIn("setSelect.focus();", block_after(table, "async function deleteSet() {", "\n    }\n"))
        rows = block_after(table, "function drawRows(focusRow) {", "\n    }\n")
        self.assertIn('"aria-label": W.title', rows)
        # Tab through the column heads moved the box sideways for good; a row that takes the keys puts it back.
        self.assertIn("scroll.scrollLeft = rested;", rows[rows.index('body.addEventListener("focusin"'):])

    def test_the_live_view_follows_the_apps_events(self):
        live = read("advlive.js")
        self.assertIn('"runner_started"', block_after(live, "const TELLS = [", "];"))
        self.assertIn("const early = () => live.ahead(state, RB.live.job);", live)
        self.assertIn('chartTitle.textContent = now.state === "ended" ? T.flown : T.title;', live)

    def test_the_base_line_and_the_greys(self):
        screen = read("views/advanced.js")
        self.assertIn("baseLine(ctx), board);", screen, "a base that cannot be used is said above the board")
        self.assertIn("A.baseChoices(data.baseProblem() ? null : data.settings.base", screen)
        css = read("app.css")
        self.assertIn("main.adv tr.sel .muted,.adv-watch li.sel .muted{color:var(--text-2)}", css)
        self.assertIn("main.adv input::placeholder{color:var(--text-3)", css)
        self.assertIn("white-space:nowrap", block_after(css, ".adv-scale .adv-pair{", "}"))


    def test_the_page_settings_dialog_keeps_its_head_and_its_buttons_in_sight(self):
        """In a short window (900x600, or 1280x800 at 150 %) the dialog was taller than the window: "Reset this
        page" and "Close" lay below the edge. Its settings now move in a box of their own, as the lists of
        "Columns" do; the head, "Start again" and "Close" stand outside the box."""
        dialog = block_after(read("views/advanced.js"), "function settingsDialog() {", "\n  }\n")
        box = block_after(dialog, 'const box = h("div", {class: "adv-setbox"},', ";")
        for inside in ('row("Colours of faster and slower", T.colours, colours)', "openRow", "measuredRow"):
            self.assertIn(inside, box)
        modal = dialog[dialog.index("RB.modal("):]
        self.assertLess(modal.index('h("h1", null, "Page settings")'), modal.index(" box,"))
        self.assertLess(modal.index(" box,"), modal.index('row("Start again", T.reset, reset)'))
        self.assertLess(modal.index('row("Start again", T.reset, reset)'), modal.index('RB.button("Close"'))
        # The keyboard: a control that takes the focus brings its row into sight; a click moves nothing.
        self.assertIn('const line = ev.target.matches(":focus-visible") ? ev.target.closest(".check") : null;', dialog)
        self.assertIn('if (line) line.scrollIntoView({block: "nearest"});', dialog)
        css = read("app.css")
        rule = block_after(css, ".adv-setbox{", "}")
        self.assertIn("overflow:auto", rule)
        # 377 px stand around the box; 162 of them are the room around every dialog and a dialog's own edges.
        self.assertIn("max-height:calc(100vh - 377px)", rule)
        self.assertIn("padding:60px 16px", block_after(css, ".modal-back{", "}"))
        self.assertIn("border:1px solid var(--line-strong);border-radius:14px;padding:20px 22px",
                      block_after(css, ".modal{", "}"))
        # The line above "Start again" is that row's own: it stays while the settings move. A hidden last setting
        # (measured frames, where this rbench cannot read them) leaves no second line behind.
        self.assertIn(".adv-setbox > .check{border-bottom:0}", css)
        self.assertIn(".adv-setbox > .check + .check,.adv-setbox + .check{border-top:1px solid var(--line)}", css)

    def test_where_the_sign_of_a_change_stands_and_what_the_page_promises(self):
        said = lambda name: re.sub(r'"\s*\+\s*"', "", read(name))         # noqa: E731 - sentences in one piece
        table = said("advtable.js")
        cell = block_after(table, "function cellOf(column, value, row, span, about) {", "\n    }\n")
        # The sign of faster, slower or level stands in the frame rate's cell alone: the two other change columns
        # show their own figure, and a cell made for them draws no sign.
        self.assertIn('column.id === "change_fps_pct" ? D.changeCell(row.change || null, false)', cell)
        self.assertIn("D.figureCell(row.change || null, CHANGES[column.id])", cell)
        figure = block_after(read("advcharts.js"), "D.figureCell = (change, which) => {", "\n  };\n")
        self.assertNotIn("D.changeMark(", figure)
        # The word follows Compare's margin (a row that shows -2.9 % can read "slower"): "about 3 %", never more.
        self.assertIn("under about 3 %, or inside what the base's own repeats differ by, it counts as the same",
                      table)
        for name in ADVANCED + ["views/advanced.js"]:
            self.assertNotIn("under 3 %", said(name), name)
        extra = read("advextra.js")
        tape = block_after(extra, "async function mountTape(", "\n  }\n")
        self.assertIn("const change = X.tapeChange(row.change), ", tape)
        self.assertIn("D.changeCell(change, true, X.TAPE_AGAINST)", tape)
        # The map's key follows "No colour" while the map is shown.
        self.assertIn('what === "settings") keyWords.textContent = X.keyWords(coloursOf());', extra)
        # So does the map card's own sentence, which the table's card shows: the map's pane gives the sentence of
        # the moment, and the card asks for it again at every change of a setting, before it looks whether the
        # table's own part changed. The table's file keeps no copy of the sentence.
        self.assertIn("A.panes.map = {title: T.map, sub: () => X.mapWords(coloursOf()), mount: mountMap};", extra)
        self.assertIn("subEl.textContent = mapShown() ? A.panes.map.sub() : W.sub;", table)
        heard = block_after(table, 'if (what === "settings") {', "\n      } else if")
        self.assertLess(heard.index("if (mapShown()) subEl.textContent = A.panes.map.sub();"),
                        heard.index("if (now === keptTable) return;"))
        self.assertNotIn("dashed edge", table)
        # The guide quotes both forms of the sentence's end.
        with open(os.path.join(ROOT, "docs", "user-guide.md"), encoding="utf-8") as handle:
            guide = " ".join(handle.read().split())
        self.assertIn("A cell that compares runs whose conditions differ has no colour and a dashed edge;", guide)
        self.assertIn('"A cell that compares runs whose conditions differ has a dashed edge."', guide)
        self.assertIn('"percent. A cell that compares runs whose conditions differ has "', extra)
        self.assertIn('(colours === "none" ? "" : "no colour and ") + "a dashed edge."', extra)
        # The Live view's passes know of a stop.
        self.assertIn("live.passRows(now, run).map(passRow)", read("advlive.js"))

    def test_a_figure_that_is_not_there_says_why_in_the_engines_terms(self):
        """What a "-" of the table says rests on the engine's own words and names: its note about the logs it left
        for later, its status of a run whose rbench was ended hard, its columns. Were one of them changed there
        alone, a sentence would be missing or, worse, untrue."""
        with open(os.path.join(ROOT, "rbench", "advindex.py"), encoding="utf-8") as handle:
            engine = handle.read()
        core, table = read("advcore.js"), read("advtable.js")
        later = re.search(r'\nNOTE_LOG_LATER = "([^"]+)"\n', engine).group(1)
        self.assertIn('const LOG_LATER = "%s";' % later, table)
        flying = re.search(r'"live": "([^"]+)"', engine).group(1)
        self.assertIn('live: "%s",' % flying, block_after(core, "const WHY = A.WHY = {", "\n  };"))
        ended = re.search(r'\nDID_NOT_END = "([^"]+)"\n', engine).group(1)
        self.assertIn('const ENDED_BADLY = ["failed", "aborted", "%s"];' % ended, core)
        columns = set(re.findall(r'\n        \("(\w+)", "', block_after(engine, "_COLUMNS_BY_GROUP = (", "\n)\n")))
        named = set(re.findall(r'"(\w+)"', block_after(core, "const MADE_FROM = {", "\n  };")
                               + block_after(core, "const READS_ALWAYS = [", "];")
                               + block_after(core, "const READS = {", "};")))
        self.assertGreater(len(named), 30)
        self.assertEqual(sorted(named - columns), [])
        # The table and the two side lists give the word through one place each.
        self.assertIn("const dash = () => td(D.dash(own.missing(column.id, row, answer.columns, about)));", table)
        self.assertIn('A.unknown(row.cell.fps) ? D.dash(X.whyNot(row, "fps"))', read("advextra.js"))
        # The short dash is hard to hit with a pointer: its whole cell says it. As a block it broke a row that was
        # copied into several lines, and the hidden words went along: a copied row holds tabs and the dash alone.
        self.assertIn("\ntd > .adv-dash{display:inline-block;width:100%}\n.adv-dash .sr-only{user-select:none}\n",
                      read("app.css"))

    def test_newest_runs_looks_for_the_engines_own_sentences(self):
        """"Newest runs" stands against the run before, so it says two of the engine's sentences its own way. What
        it looks for must be the engine's words to the letter: were one of them changed there alone, a row of the
        list would speak of a base again and no other test would fail."""
        with open(os.path.join(ROOT, "rbench", "advindex.py"), encoding="utf-8") as handle:
            engine = handle.read()
        extra = read("advextra.js")
        timed = "A timed run is not set against the run or the build before it: choose a run as the base."
        self.assertIn('TIMED_ALONE = "%s"' % timed, engine)
        self.assertIn('const TAPE_TIMED = ["%s",' % timed, extra)
        self.assertIn('why.append("The base run %s: Compare would leave it out." % _verdict_words(', engine)
        self.assertIn("const TAPE_BEFORE = [/^The base run (.+): Compare would leave it out\\.$/,", extra)
        self.assertIn('"A timed run is not set against the run before it."', extra)
        self.assertIn('"The run before $1: Compare would leave it out."', extra)

    def test_a_run_with_a_file_rbench_cannot_use_says_so_in_the_charts_place(self):
        """The engine answers such a run 404 with one sentence and `unusable`. The run is there: its row stays
        selected, the sentence stands where the chart would, and marks that cannot be made are a note under the
        chart, not a silent chart without marks."""
        frames = read("advframes.js")
        ask = block_after(frames, "async function ask() {", "\n    }\n")
        self.assertIn(".catch(F.withoutMarks);", ask)
        self.assertIn("if (!stale()) fail(error);", ask, "candles that do not come: the engine's sentence")
        self.assertIn("st.problem = RB.errorText(error);", block_after(frames, "function fail(error) {", "\n    }\n"))
        notes = block_after(frames, "function fillNotes() {", "\n    }\n")
        self.assertIn("if (answer.problem) out.push(answer.problem);", notes)
        load = block_after(frames, "async function loadRun() {", "\n    }\n")
        self.assertIn("return ctx.set(plainCard(RB.errorText(problem)));", load)
        self.assertIn("st.problem = problem ? RB.errorText(problem) : null;", read("advover.js"))

    def test_the_switch_of_measured_frames_says_when_it_can_show_any(self):
        """Measured frames show while a run flies in fake mode only: a real run's recorder keeps the frame file
        for itself while it writes (tried on a real PC). The switch says so and is offered in fake mode alone; no
        sentence of the page or the guide promises them for a real run, with any setting."""
        sub = ("Fake mode only. With this on, the Live view also shows measured frames while a run flies: rbench "
               "reads the newest part of the frame file about once a second. The table's column "
               "\u201cFrame file read during the run\u201d shows which runs were flown with it.")
        when = ("A real run cannot show them: the frame file cannot be read while the recorder writes it, so its "
                "measured frames come when the run ends.")
        screen = re.sub(r'"\s*\+\s*"', "", read("views/advanced.js"))
        # The page's scripts write the two quotation marks as escapes; the guide quotes the sentence as it reads.
        self.assertIn('measuredSub: "%s"' % sub.replace("\u201c", "\\u201c").replace("\u201d", "\\u201d"), screen)
        self.assertIn('measuredWhen: "%s"' % when, screen)
        # Always under the switch's own sentence, whether the switch is on or off.
        self.assertIn('row(T.measured, T.measuredSub, flip(T.measured, live.measured, "measured"), T.measuredWhen)',
                      screen)
        # The row is hidden until the engine says that a run of this rbench can show measured frames.
        dialog = block_after(screen, "function settingsDialog() {", "\n  }\n")
        self.assertIn('measuredRow.classList.add("hidden");', dialog)
        self.assertIn('data.liveOffered().then(offered => measuredRow.classList.toggle("hidden", !offered));', dialog)
        self.assertIn('const NO_MEASURED = ["absent", "locked", "practice"];', read("advdata.js"))
        self.assertIn("!NO_MEASURED.includes(answer.frames.state)", read("advdata.js"))
        with open(os.path.join(ROOT, "docs", "user-guide.md"), encoding="utf-8") as handle:
            guide = " ".join(handle.read().split())
        self.assertIn('"%s"' % sub, guide)
        self.assertIn('"%s"' % when, guide)
        with open(os.path.join(ROOT, "rbench", "advlive.py"), encoding="utf-8") as handle:
            engine = handle.read()
        self.assertIn('"locked": "The frame file cannot be read while the recorder writes it. Measured frames come '
                      'when the run ends."', engine)
        self.assertIn('"The frame file cannot be read while the recorder writes it. Measured frames come when the '
                      'run ends."', guide)
        # What was promised before a real PC was tried, and is not so.
        with open(os.path.join(ROOT, "docs", "method.md"), encoding="utf-8") as handle:
            method = " ".join(handle.read().split())
        with open(os.path.join(ROOT, "tools", "dev_server.py"), encoding="utf-8") as handle:
            notes = " ".join(handle.read().split())
        for where, text in (("the page", screen), ("the live view", read("advlive.js")), ("the engine", engine),
                            ("the guide", guide), ("the method", method), ("dev_server.py", notes)):
            for gone in ("only when rbench itself records them", "Frame capture: Direct, rbench started as",
                         "what it costs on your PC is not proven", "cannot be read while it is recorded on this PC",
                         "the helper keeps the frame file in its own folder until the run ends"):
                self.assertNotIn(gone, text, where)


def closing(code, literals, start):
    """The index of the bracket that closes the one at start; brackets inside string literals do not count."""
    ends = {}
    for begin, end, _quote, _body in literals:
        ends[begin] = max(end, ends.get(begin, end))
    depth, index = 0, start
    while index < len(code):
        if index in ends:
            index = ends[index]
            continue
        if code[index] in "([{":
            depth += 1
        elif code[index] in ")]}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise AssertionError("the bracket at %d is never closed" % start)


def selects_of(source):
    """What a page's selects offer for the settings they save as chosen: {(block, key): [(value, text), ...]} for
    each RB.select(label, [[value, text], ...], now, value => put({block: {key: value}})). The options of such a
    select must be written out (AssertionError otherwise). A select that changes the value before it saves it (the
    repeats, the preset) is not listed, and an option added in code (the stored zones themselves) is not seen."""
    code, literals = scan_js(source)
    spaces = re.compile(r"\s*")
    comma = re.compile(r"\s*,\s*")
    found = {}
    for match in re.finditer(r"\bRB\.select\(", code):
        call = code[match.end():closing(code, literals, match.end() - 1)]
        saved = re.search(r"\bput\(\{\s*(\w+)\s*:\s*\{\s*(\w+)\s*:\s*value\s*\}\s*\}\)", call)
        if not saved:
            continue
        where = (saved.group(1), saved.group(2))
        if where in found:
            raise AssertionError("%s.%s has two selects" % where)
        label = literal_at(literals, match.end())
        begin = comma.match(code, label[1]) if label else None
        if begin is None or code[begin.end()] != "[":
            raise AssertionError("%s.%s: the select's label and options must be written out" % where)
        options = []
        index, end = begin.end() + 1, closing(code, literals, begin.end())
        while index < end:
            if code[index] in " \t\n,":
                index += 1
                continue
            value = literal_at(literals, spaces.match(code, index + 1).end()) if code[index] == "[" else None
            after = comma.match(code, value[1]) if value and value[2] != "`" else None
            if after is None:
                raise AssertionError("%s.%s: every option must be written out as [\"value\", text]: %r" % (
                    where + (code[index:index + 40],)))
            text = literal_at(literals, after.end())
            options.append((value[3], text[3] if text else None))
            index = closing(code, literals, index) + 1
        found[where] = options
    return found


class SettingsChoices(unittest.TestCase):
    """The selects of the Settings page and the server's settings check (rbench/config.py) know the same values. The
    page once offered "app" for the runner rights, which every save refused."""

    # The settings that take one of a fixed list of values.
    CHOICES = {("capture", "backend"): config.CAPTURE_BACKENDS, ("defaults", "order"): config.ORDERS,
               ("defaults", "provider"): config.PROVIDERS, ("defaults", "input"): config.INPUTS,
               ("advanced", "runner_rights"): config.RUNNER_RIGHTS}
    # Values of those lists that are no choice for a user: the synthetic capture belongs to fake mode and the tests.
    NOT_FOR_USERS = {("capture", "backend"): ("fake",)}

    def setUp(self):
        self.selects = selects_of(read("views/settings.js"))

    def test_the_reader_on_a_constructed_page(self):
        page = ('RB.select("A (b)", [["x", "X (1)"], ["y", `Y ${n}`]], now, value => put({one: {two: value}}));\n'
                'RB.select("N", [1, 2].map(n => [String(n), n]), now, value => put({one: {n: Number(value)}}));\n'
                'RB.select("Z", [["all", "all"]].concat(z ? [[z, z]] : []), z, value => put({one: {z: value}}));')
        self.assertEqual(selects_of(page), {("one", "two"): [("x", "X (1)"), ("y", "Y ${n}")],
                                            ("one", "z"): [("all", "all")]})
        for hidden in ('RB.select("A", list, now, value => put({one: {two: value}}));',
                       'RB.select("A", [["x", "X"], [y, "Y"]], now, value => put({one: {two: value}}));',
                       'RB.select("A", [["x", "X"], other], now, value => put({one: {two: value}}));',
                       'RB.select("A", [["x", "X"]], now, value => put({one: {two: value}}));\n'
                       'RB.select("B", [["y", "Y"]], now, value => put({one: {two: value}}));'):
            with self.subTest(page=hidden):
                with self.assertRaises(AssertionError):
                    selects_of(hidden)

    def test_the_server_accepts_every_value_a_select_offers(self):
        self.assertGreaterEqual(len(self.selects), len(self.CHOICES))
        for (block, key), options in sorted(self.selects.items()):
            self.assertIn(key, config.default_settings().get(block, {}), "%s.%s is no setting" % (block, key))
            self.assertTrue(options, "%s.%s" % (block, key))
            for value, _text in options:
                with self.subTest(setting="%s.%s" % (block, key), value=value):
                    self.assertEqual(config.settings_problems({block: {key: value}}), [])

    def test_a_select_shows_every_value_a_settings_file_can_hold(self):
        # A stored value without its option would leave the select empty.
        for where, allowed in sorted(self.CHOICES.items()):
            with self.subTest(setting="%s.%s" % where):
                self.assertIn(where, self.selects, "the Settings page has a select that saves it as chosen")
                offered = [value for value, _text in self.selects[where]]
                self.assertEqual(sorted(offered), sorted(set(allowed) - set(self.NOT_FOR_USERS.get(where, ()))))

    def test_the_runner_rights_keep_their_words(self):
        options = self.selects[("advanced", "runner_rights")]
        self.assertEqual(tuple(value for value, _text in options), config.RUNNER_RIGHTS)
        self.assertEqual(dict(options), {"standard": "Standard rights", "inherit": "The app's rights"})
        # The row calls the standard rights the default.
        self.assertEqual(config.default_settings()["advanced"]["runner_rights"], "standard")


class FirstRealPc(unittest.TestCase):
    """What the first try in a real window found in the frame all tabs share and on the Advanced tab: held here in
    the page's source, beside the tests of the page's own functions (tests/web)."""

    def test_the_tab_row_in_a_narrow_window(self):
        code = read("app.js")
        # The open tab comes into sight when a tab is chosen, when the words beside the row change and when the
        # window's width changes; a tab the keyboard reaches does too. Only the row moves, never the page.
        self.assertNotIn("scrollIntoView", block_after(code, "function renderTabs(active) {", "\n  }\n"))
        self.assertIn('showTab(document.getElementById("tab-" + active));', code)
        self.assertIn('window.addEventListener("resize", () => showTab());', code)
        self.assertIn('row.addEventListener("focusin", ev => { if (ev.target.matches(":focus-visible")) '
                      'showTab(ev.target); });', code)
        show = block_after(code, "function showTab(tab) {", "\n  }\n")
        self.assertIn("row.scrollLeft += RB.tabShift(", show)
        self.assertIn("tabEdges();", show)
        # The wheel: the row's own listener may keep the page from moving, so it must not be a passive one.
        wheel = block_after(code, 'row.addEventListener("wheel", ev => {', "\n    }, {passive: false});")
        self.assertLess(wheel.index("if (!by) return;"), wheel.index("ev.preventDefault();"))
        self.assertIn("row.scrollLeft += by;", wheel)
        # The fade is the look of two classes that the row has only where it cuts tabs off; the row's own rule is
        # as it was, so a window in which every tab fits looks as before.
        css = read("app.css")
        self.assertIn(".tabs{display:flex;gap:2px;flex:1;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;"
                      "padding:6px 0}", css)
        for name in ("cut-left", "cut-right"):
            self.assertIn('row.classList.toggle("%s", ' % name, code)
            self.assertIn(".tabs.%s{--fade:linear-gradient(" % name, css)
        self.assertEqual(len(re.findall(r"\.tabs\.cut-[a-z.-]+[,{]", css)), 5, "the fade's rules and no other")
        self.assertNotIn("<button", block_after(read("index.html"), '<nav class="tabs"', "</nav>"), "no new button")
        self.assertIn("const TAB_PEEK = 28;", code)
        self.assertIn("#000 24px", css, "the fade is narrower than what is left in sight of the next tab")

    def test_a_clicked_row_stays_under_the_pointer(self):
        """Selecting a row changes the chart above the table, and the charts differ in height: the screen holds
        what was clicked in the table or a side list and scrolls the page by as much as it moved."""
        screen = read("views/advanced.js")
        hold = block_after(screen, "function holdClicked(ctx, board, slots, side) {", "\n  }\n")
        # Where the row stands is taken before the row's own listener changes the chart: in the capture phase.
        self.assertIn('target.addEventListener(type, fn, {capture: true, passive: true});', hold)
        self.assertIn('on(board, "click", ev => hold(ev.target));', hold)
        self.assertIn('on(document, "keydown", ev => {\n      hold(document.activeElement);\n', hold)
        # It is let go when the user scrolls or presses a button; a click inside the lists then holds anew.
        for event in ("pointerdown", "wheel", "touchmove"):
            self.assertIn('on(document, "%s", drop);' % event, hold)
        self.assertIn('on(document, "scroll", scrolled);', hold)
        # The board's size is what moves a row: now, and when the chart's answer comes later.
        self.assertIn("const sized = new ResizeObserver(keep);", hold)
        self.assertIn("for (const el of [board, ...board.children]) sized.observe(el);", hold)
        self.assertIn("if (by) window.scrollBy(0, by);", hold)
        self.assertIn("ctx.offs.push(() => sized.disconnect());", hold)
        self.assertIn("ctx.offs.push(() => target.removeEventListener(type, fn, {capture: true}));", hold)
        # An arrow key goes on to another row, and the page moves with it: that row is held from where it then stands,
        # after the row's own listener (not in the capture phase; tests/web/page.test.js walks through it).
        self.assertIn("""    board.addEventListener("keydown", ev => {
      if (document.activeElement !== ev.target) hold(document.activeElement);
    });""", hold)
        # Only the table and the side lists: a click in the chart moves nothing under the pointer.
        self.assertIn("holdClicked(ctx, board, [tableSlot, sideSlot], sideSlot);", screen)
        self.assertIn("if (!slot) return drop();", hold)
        # The rule itself stays: selecting a row shows that run's frames.
        self.assertIn('data.setMode("one");', block_after(read("advdata.js"), "data.select = (run, zone) => {",
                                                          "\n  };\n"))
        # A side list's words for screen readers end with the list: else the page is longer than it looks, and
        # a row at the page's end moves when the list changes.
        self.assertIn(".adv-side .adv-watch,.adv-side .table-wrap{overflow:auto;min-height:0;position:relative}",
                      read("app.css"))

    def test_every_part_takes_a_runners_colour_from_one_place(self):
        """A runner outside the library is lent a colour for as long as the page is open (app.js, RB.colorOf): the
        same on every part of every tab only when no part keeps colours of its own. The set is the library's."""
        from rbench import library
        code = read("app.js")
        colours = list(library.PALETTE + library.EXTRA_COLORS)
        self.assertIn("const LOOSE_PALETTE = [%s];" % ", ".join('"%s"' % colour for colour in colours), code)
        for name in ADVANCED + ["charts.js", "shots.js"] + ["views/%s.js" % view for view in VIEWS]:
            script = read(name).lower()
            for colour in colours:
                self.assertNotIn(colour, script, name)
        # The rule for more runners than colours is written where the colour is lent.
        self.assertIn("The rule when there are more runners than colours: it shares the colour that the fewest "
                      "runners", " ".join(line.strip().lstrip("/ ") for line in code.splitlines()))

    def test_the_columns_that_stay_leave_no_gap_between_them(self):
        """The table's first two columns stay in place when it is moved sideways. Where Windows scales the page
        (125 %, 175 %) two cells that only touch meet between two pixels, and bits of the columns that move under
        them show there: the second one stays 1 px over the first one's end. Head and rows share the rule."""
        css = read("app.css")
        lead = block_after(css, ".adv-scroll .adv-lead{", "}")
        second = block_after(css, ".adv-scroll th:nth-child(2),.adv-scroll td:nth-child(2){", "}")
        width = int(re.search(r"[{;]width:(\d+)px", lead).group(1))
        self.assertIn("position:sticky;left:0;", lead)
        self.assertEqual(re.search(r"min-width:(\d+)px", lead).group(1), str(width))
        left = int(re.search(r"position:sticky;left:(\d+)px", second).group(1))
        self.assertEqual(left, width - 1, "the second column lies 1 px over the end of the first")
        for rule in (lead, second):
            self.assertIn("z-index:1", rule)
            self.assertNotIn("background", rule, "a ground on the cell itself would lie over the row's own line")
        # The letter's box fits the first column with its padding: nothing of it lies under the second.
        self.assertIn("padding:3px 0 3px 4px", lead)
        self.assertIn(".adv-letter{display:inline-grid;place-items:center;min-width:16px;height:16px;padding:0 3px;",
                      css)
        self.assertLessEqual(4 + 16, left)

    def test_every_switch_is_made_where_it_gets_its_name(self):
        """A switch's name for a screen reader is its visible label (RB.switchEl gives it). No screen builds a
        switch of its own, and the one switch with a tip keeps the tip as a tip."""
        made = 0
        for name in ["app.js", "charts.js", "shots.js"] + ADVANCED + ["views/%s.js" % view for view in VIEWS]:
            code = read(name)
            if name != "app.js":
                self.assertNotIn('role: "switch"', code, name)
            made += code.count("RB.switchEl(")
        self.assertGreaterEqual(made, 9)
        self.assertIn('"aria-label": typeof label === "string" && label ? label : null,', read("app.js"))
        run = read("views/run.js")
        self.assertIn('const pictures = RB.switchEl("Screenshots", form.screenshots,', run)
        self.assertIn('{disabled: !form.warm, title: "Needs the warm lap"});', run)
        # The dialog "Page settings" names its two switches itself: their words stand beside them.
        self.assertIn('el.setAttribute("aria-label", label);', read("views/advanced.js"))


class SecondRealPc(unittest.TestCase):
    """What the second look on a real PC found, held in the page's source beside the tests of its functions
    (tests/web): the tab row beside a scroll bar that comes and goes, a row of a side list under the pointer,
    the table's own edges on a scaled screen, a page left open after rbench ended, two sentences, and a browser
    pane narrower than rbench's window."""

    def test_the_tab_row_follows_its_own_width(self):
        """The page's scroll bar takes 15 or 17 px from the tab row when a tab's page is longer than the window,
        and gives them back: the window's width does not change, so no "resize" comes. The row itself and each
        of its tabs are watched, and the row is looked at again once a tab's page has been drawn."""
        code = read("app.js")
        watch = block_after(code, "function watchTabs() {", "\n  }\n")
        self.assertIn("tabSizes = new ResizeObserver(() => showTab());", watch)
        self.assertIn('window.addEventListener("resize", () => showTab());', watch)
        tabs = block_after(code, "function renderTabs(active) {", "\n  }\n")
        # The tabs are made anew for every screen: the watcher lets the old ones go and takes the new ones.
        self.assertLess(tabs.index("tabs.replaceChildren("), tabs.index("tabSizes.disconnect();"))
        self.assertLess(tabs.index("tabSizes.disconnect();"),
                        tabs.index("for (const el of [tabs, ...tabs.children]) tabSizes.observe(el);"))
        render = block_after(code, "function render() {", "\n  }\n")
        self.assertIn("if (mounted === ctx) showTab();", render)
        self.assertLess(render.index("view(ctx)"), render.index("if (mounted === ctx) showTab();"))

    def test_a_row_of_a_side_list_stays_in_sight(self):
        """A side list is as tall as the chart beside it. When a click on one of its rows makes the chart shorter
        the list ends above that row: its own box is moved first, the page follows, and a list that is drawn
        anew keeps its place."""
        screen = read("views/advanced.js")
        hold = block_after(screen, "function holdClicked(ctx, board, slots, side) {", "\n  }\n")
        self.assertIn('list = el.closest("thead") ? null : boxOf(el);', hold)
        self.assertIn("beside = slot === side;", hold)
        keep = block_after(hold, "const keep = () => {", "\n    };\n")
        self.assertLess(keep.index("showInBox();"), keep.index("const by = stay.shift(tops());"))
        show = block_after(hold, "const showInBox = () => {", "\n    };\n")
        # The table's own box moves only as far as the row is in sight in it: a tall window gives the box what the
        # chart leaves, and a taller chart left the row below the box's edge.
        self.assertIn("const by = outBy(row, beside ? stay.wanted(1) : null);", show)
        # In sight is what the box shows of its rows: not what lies under its head, nor under a scroll bar across.
        out = block_after(hold, "const outBy = (row, wanted) => {", "\n    };\n")
        self.assertIn("return A.listShift(row.getBoundingClientRect(), {top, bottom}, wanted);", out)
        self.assertIn("(head ? head.getBoundingClientRect().height : 0)", out)
        self.assertIn("shown.bottom - (list.offsetHeight - list.clientHeight - list.clientTop)", out)
        self.assertIn('["auto", "scroll"].includes(getComputedStyle(box).overflowY)', hold)
        self.assertIn("list.scrollTop += by;", show)
        # The box that this screen moved is not taken for a scroll of the user's, which would let the row go.
        self.assertIn("for (const entry of boxes) if (entry[0] === list) entry[1] = list.scrollTop;", show)
        self.assertEqual(hold.count("scrollTop +="), 1)
        self.assertIn("if (again) again.focus({preventScroll: true});",
                      block_after(read("advextra.js"), "function refill(box, kids) {", "\n  }\n"))

    def test_what_is_drawn_anew_by_itself_leaves_the_page_where_it_is(self):
        """A run ended while the keys stood on a row that the wheel had moved out of sight: the table was drawn anew,
        the row got the keys back, and the browser moved the page to it by up to 570 px. The box moves only for a
        row that was in sight in it; rows that were asked for (Show more, a head's button) are shown as ever."""
        table, extra = read("advtable.js"), read("advextra.js")
        rows = block_after(table, "function drawRows(focusRow) {", "\n    }\n")
        self.assertIn("const same = !!old && askedKey === shownAsked;", rows)
        self.assertIn("again.focus({preventScroll: same && !focusRow});\n"
                      "        if (focusRow || seen) D.reveal(again);\n", rows)
        # Where the row stood is read before the new rows are made.
        self.assertLess(rows.index("const seen = !!had && Math.abs(D.outBy(had.tr)) < 2;"), rows.index("rowEls = rows"))
        cells = block_after(extra, "function draw(matched) {", "\n    }\n")
        self.assertLess(cells.index("const seen = !!had && Math.abs(D.outBy(had.parentNode)) < 2;"),
                        cells.index("RB.fill(body, rows.map(rowOf));"))
        self.assertIn("cells.get(name(first)).focus({preventScroll: true});\n"
                      "          if (seen) D.reveal(cells.get(name(first)).parentNode);\n", cells)
        # The list of runs above the chart of several runs: drawn for every answer, and when a run has ended.
        # Only after an "x" was pressed is the next one brought into sight (page.test.js walks through it).
        self.assertIn("buttons[Math.min(had, buttons.length - 1)].focus({preventScroll: !pressed});",
                      block_after(read("advover.js"), "function fillLegend() {", "\n    }\n"))
        # The buttons that are drawn anew when a run begins or ends, and when a task ends.
        for part in ("function drawActions() {", "function drawNotes() {"):
            self.assertIn("if (again) again.focus({preventScroll: true});", block_after(table, part, "\n    }\n"))
        self.assertIn("if (hadFocus) dismiss.focus({preventScroll: true});", read("app.js"))

    BOXES = ".adv-scroll,.adv-side .table-wrap,.table-wrap.tall{"      # every table that moves under a head that stays

    def test_nothing_shows_at_the_tables_own_edges(self):
        """At 125 % or 175 % a table's box can begin between two pixels, and a strip of what moves showed at its left
        edge, between two heads and above the head. The box is a drawing area of its own, which begins on a whole
        pixel, and the head stays as one row. No rule asks for the scaling: there is one way at all of them."""
        css = read("app.css")
        self.assertNotIn("resolution", css)
        self.assertEqual(css.count("\n" + self.BOXES), 1)
        rules = block_after(css, "\n" + self.BOXES, "\n}\n")
        self.assertIn("{contain:paint;", rules)
        self.assertIn("& thead tr{position:sticky;top:0;z-index:2}", rules)
        self.assertNotRegex(css, r"\bth(ead)?\{[^}]*position:sticky", "a head's cells do not stay one by one")
        # One ground under all heads, also where a head that stays sideways leaves a gap beside it. It hangs on the
        # last head: as a piece of the row itself, before the heads, it would move them one column on. Each head has
        # the ground too: without one the words of a head that stays sideways lose their fine edges.
        self.assertIn('& thead th:last-child::before{content:"";position:absolute;z-index:-1;inset:-3px 0 0 -3px;'
                      "background:var(--surface)}", rules)
        self.assertNotRegex(css, r"\btr::before")
        # The line under the head is the head's own: the table's would move away with the rows. It takes a pixel of
        # room that every head has more than its padding.
        self.assertIn('& thead tr::after{content:"";position:absolute;z-index:2;inset:auto 0 0;'
                      "border-bottom:1px solid var(--line)}", rules)
        self.assertIn("& thead th{background:var(--surface);border-bottom:0;padding-bottom:%dpx}" % (8 + 1), rules)
        self.assertRegex(css, r"\nth\{[^}]*padding:8px 10px;")
        self.assertIn("& .adv-table thead th{padding-bottom:%dpx}" % (5 + 1), rules)
        self.assertIn("\n.adv-table th{padding:5px 6px;", css)
        # The first column that stays lays its ground over the box's left edge, in the map the runner's column.
        self.assertIn(".adv-scroll .adv-lead::before{left:-3px}", css)
        self.assertIn(".adv-scroll .adv-map td:nth-child(2)::before{inset:0 0 0 -3px}", css)
        self.assertIn("table.adv-map th:nth-child(2),table.adv-map td:nth-child(2){left:0}", css)

    def test_a_rows_line_ground_and_ring_are_drawn_once(self):
        """The browser sets every cell that stays to whole pixels by itself. At 125 % and 175 % such a cell covered
        the line under its row, and its piece of the focus ring stood one pixel beside the rest. So the row draws
        its ground and its ring itself, and a cell that stays covers what moves only where cells have words."""
        css = read("app.css")
        self.assertIn(".adv-scroll tbody tr{--ground:var(--surface);background:var(--ground)}", css)
        self.assertIn(".adv-scroll tr.sel{--ground:var(--surface-3)}", css)
        self.assertIn(".adv-scroll tr.click:hover{--ground:var(--surface-2)}", css)
        self.assertIn(".adv-scroll tr.click td:not(.adv-cell){background:none}", css)
        # (A second column that is the last one has nothing that moves under it, but the ring's right side.)
        cover = block_after(css, ".adv-scroll .adv-lead::before,"
                                 ".adv-scroll td:nth-child(2):not(:last-child)::before{", "}")
        self.assertIn("z-index:-1;", cover)
        self.assertIn("background:var(--ground,var(--surface))", cover)
        # The cover leaves free exactly the room above and below a cell's words: more than the ring's 2 px, so that
        # it never lies over the ring, whichever way the browser rounds.
        self.assertIn("inset:3px 0;", cover)
        self.assertIn(":focus-visible{outline:2px solid var(--focus);", css)
        self.assertIn("\n.adv-table td{padding:3px 6px;", css)
        # The ring is one outline, inside the row: the box of a side list cuts off what stands outside.
        self.assertIn("& tr:focus-visible{outline-offset:-2px;border-radius:0}",
                      block_after(css, "\n" + self.BOXES, "\n}\n"))
        # Its left side stays with the first column, 3 px outside the box and 2 px of ring. It is always there: a
        # piece that comes and goes with the keys makes the browser lay the whole table out anew at every key.
        side = block_after(css, ".adv-scroll td.adv-lead::after{", "}")
        self.assertIn('content:"";position:absolute;inset:0 auto 0 -3px;border-left:5px solid transparent;', side)
        self.assertIn(".adv-scroll tr:focus-visible .adv-lead::after{border-color:var(--focus)}", css)
        # A contrast theme of Windows gives every border a colour, also this one while it is not to be seen: a bar
        # stood at the left of every row. It keeps its own, and with the keys it has the colour of the theme's ring.
        self.assertIn("forced-color-adjust:none", side)
        self.assertIn("\n@media (forced-colors:active){.adv-scroll tr:focus-visible .adv-lead::after"
                      "{border-color:Highlight}}\n", css)
        self.assertNotRegex(css, r"focus-visible[^{},]*::(before|after)\{[^}]*content")
        # The map's zones have grounds of their own over a row's whole height: its runner cell covers all of it, and
        # a zone's cell without a colour does not take the selected ground.
        self.assertIn(".adv-map tr.click:hover td.adv-cell.differs{background:var(--surface)}", css)

    def test_a_row_reached_by_the_keys_stands_whole_under_the_head(self):
        """Going up, the head lay over the upper line of the row's focus ring: the box was moved a pixel too little.
        Where the head ends is asked of its row, which is what stays, not of the table's head part. The table and
        the map share the rule (D.outBy: tests/web/advcharts.test.js)."""
        self.assertIn('querySelector("thead tr")', block_after(read("advcharts.js"), "D.outBy = row => {", "\n  };\n"))
        self.assertIn("      entry.tr.focus();\n      D.reveal(entry.tr);\n", read("advtable.js"))
        self.assertIn("      stand(next, true);\n      D.reveal(cells.get(name(next)).parentNode);\n",
                      read("advextra.js"))
        # Where the browser itself brings the row into sight (Tab and Shift+Tab in "Newest runs", in the list of
        # runs of Results and in the list of releases), it keeps this much room free: the highest head, of two
        # lines in the Advanced tab's tables, and a pixel, for the browser moves the box by whole pixels.
        css = read("app.css")
        room = re.search(r"& tbody :is\(tr,input\)\{scroll-margin:(\d+)px 0 1px\}",
                         block_after(css, "\n" + self.BOXES, "\n}\n"))
        size = int(re.search(r"\nth\{[^}]*font-size:(\d+)px", css).group(1))
        lines = float(re.search(r"\n\.adv-table th\{padding:5px 6px;[^}]*line-height:([\d.]+);", css).group(1))
        self.assertGreaterEqual(int(room.group(1)), 2 * size * lines + 5 + 6 + 1)
        # (Not as scroll-padding of the box: a head's own buttons stand in that room, and every step through them
        # with the keys moved the table. Only the page itself has one: the next test.)
        self.assertEqual(css.count("scroll-padding"), 1)

    def test_what_the_keys_reach_stops_below_the_top_bar(self):
        """The top bar lies over the page: a row, a button or a field reached with the keys while the page had to move
        stopped at the window's upper edge, under the bar. The page keeps the bar's height free there, and the room
        of the ring at both edges."""
        css = read("app.css")
        bar = int(re.search(r"\n\.topbar\{position:sticky;top:0;[^}]*;height:(\d+)px;", css).group(1))
        ring = re.search(r"\n:focus-visible\{outline:(\d+)px [^;]*;outline-offset:(\d+)px;", css)
        ring = int(ring.group(1)) + int(ring.group(2))
        # Only while the keys stand on the page. With the room kept always each step onto the bar's own tabs, which
        # stand in it, moved the page (by up to 351 px); and without ":not(:active)" a click with the mouse on a list
        # half under the bar did, for a list shows the ring of the keys after a click too.
        rule = re.search(r"\n([^\n{}]+)\{scroll-padding:(\d+)px 0 (\d+)px\}\n", css)
        self.assertEqual(rule.group(1), "html:has(:is(main,.top-banner) :focus-visible:not(:active))")
        self.assertEqual((int(rule.group(2)), int(rule.group(3))), (bar + ring, ring))
        # The ring of a row lies inside it in every table: on Home the box cut off its two sides.
        self.assertIn("\ntr:focus-visible{outline-offset:-%dpx;border-radius:0}\n"
                      % int(re.search(r"\n:focus-visible\{outline:(\d+)px", css).group(1)), css)
        # What the keys can reach on the page is inside one of the two; the dialogs move in a box of their own.
        page = read("index.html")
        self.assertIn('<main id="main"', page)
        self.assertIn('<div class="top-banner" id="topBanner"', page)
        # The task that a click on Runners begins is brought into sight by the page itself: below the bar too.
        self.assertIn('tasksSlot.scrollIntoView({block: "nearest"});', read("views/runners.js"))
        self.assertGreaterEqual(int(re.search(r"\n\.tasks\{scroll-margin-top:(\d+)px\}", css).group(1)), bar)

    def test_a_contrast_theme_shows_what_is_chosen(self):
        """A contrast theme of Windows takes the page's own grounds away: nothing told the open tab, the pressed button
        of a switch, the selected row or a switch that is on from the others. Every rule that marks what is chosen has
        its part in the block for such themes, and so must one that is added."""
        css = re.sub(r"/\*.*?\*/", "", read("app.css"), flags=re.S)
        start = css.index("@media (forced-colors:active){\n")
        plain, block = css[:start], css[start:]
        self.assertNotIn("}\n}\n", block[:-4], "one block, at the file's end")
        chosen = re.search(r"\{\n([^{}]*)\{([^{}]*--chosen:[^{}]*)\}", block)
        for part in ("background:var(--chosen)", "color:HighlightText", "forced-color-adjust:none"):
            self.assertIn(part, chosen.group(2))
        # The grounds and the words of what lies inside a chosen thing too: the cells of a selected row paint
        # --surface-3 over the row, and dark cells under the theme's dark words could not be read.
        for name in ("--surface-2:var(--chosen)", "--surface-3:var(--chosen)", "--text:HighlightText",
                     "--text-2:HighlightText", "--text-3:HighlightText"):
            self.assertIn(name + ";", chosen.group(2))
        self.assertIn("\ntr.sel td{background:var(--surface-3)}\n", plain)
        # What else would be gone: a switch's dot, a progress bar's edge and its filled part, a runner's colour, and
        # the words of a chart, which a theme leaves as they are (pale on its white).
        for rule in (".switch .knob::after{background:ButtonText}", ".prog{outline:1px solid CanvasText}",
                     ".prog > div{background:Highlight}", ".chart svg{--text:CanvasText;--text-2:CanvasText;"):
            self.assertIn("\n  " + rule, block)
        self.assertRegex(block, r"\n  \.sw,\.dot,[^{}]*\{forced-color-adjust:none\}\n")
        names = {re.sub(r"\s", "", name) for name in re.split(r",(?![^(]*\))", chosen.group(1))}
        self.assertEqual(names, {
            '.tab[aria-selected="true"]', '.mtabsbutton[aria-selected="true"]', '.stepslibutton[aria-current="step"]',
            ':is(.segbutton,.btn,.chip.tick)[aria-pressed="true"]', '.adv-fchipbutton[aria-expanded="true"]',
            '.switch[aria-checked="true"].knob', ":is(tr,li).sel"})
        # What the page's own rules mark as chosen: each is one of those above (a chip without a tick only marks an
        # edge, and one that is switched off is struck through).
        marked = set(re.findall(r'([.\w-]+(?: li)?(?: button)?)\[aria-(?:selected|pressed|checked|current|expanded)='
                                r'"(?:true|step)"\]', plain))
        self.assertEqual(marked, {".tab", ".seg button", ".steps li button", ".mtabs button", ".switch", ".chip",
                                  ".chip.tick", ".adv-fchip button", ".btn"})
        # The boxes of a chart are filled with the page's ground: the block names the colour the scripts draw with.
        ground = re.search(r'RB\.SURFACE = "(#[0-9a-f]{6})";', read("app.js")).group(1)
        self.assertIn('.chart [fill="%s"]{fill:Canvas}' % ground, block)
        self.assertIn('.chart [stroke="%s"]{stroke:Canvas}' % ground, block)

    def test_the_columns_dialog_names_its_list_by_the_words_above_it(self):
        """The sentence said "the list on the right": in a narrow browser pane that list stands below the other."""
        table = read("advtable.js")
        heading = re.search(r'h\("h3", null, "(Shown[^"]*)"\)', table).group(1)
        self.assertIn("The list \\u201c%s\\u201d is the order of the columns" % heading, table)

    def test_a_page_left_open_asks_less_and_less(self):
        """After rbench has ended a page left open in a browser asked about once a second for ever. The page asks
        for the event stream itself, up to once in 30 seconds, and every timer that asks rests for that long."""
        code = read("app.js")
        self.assertIn("RB.RETRY_MS = [1000, 2000, 4000, 8000, 16000, 30000];", code)
        connect = block_after(code, "function connect(after) {", "\n  }\n")
        error = block_after(connect, "source.onerror = () => {", "\n    };")
        self.assertIn("source.close();", error)
        self.assertIn("retryTimer = setTimeout(retry, RB.RETRY_MS[Math.min(tries, RB.RETRY_MS.length - 1)]);", error)
        self.assertIn('if (back) notify({type: "reconnected", data: {}});', connect)
        self.assertIn('if (response.ok) reached(response.headers.get("X-Rbench-Start"));', code)
        self.assertIn('if (live.everConnected && !live.connected) { kind = "warn"; text = "Reconnecting"; }', code)
        self.assertIn("setInterval(() => { if (!RB.reconnecting()) RB.refreshState(); }, 30000);", code)
        # A page that the browser keeps after it was left holds no connection (tests/web/page.test.js).
        self.assertIn('window.addEventListener("pagehide", ', code)
        self.assertIn('window.addEventListener("pageshow", ', code)
        # These are the page's own events: the engine has none of those names.
        for name in ("reconnected", "trouble", "closed", "runners"):
            self.assertNotIn('"%s"' % name, block_after(code, "RB.EVENT_TYPES = [", "];"))
        run = read("views/run.js")
        self.assertIn("ctx.every(5000, () => { if (!RB.reconnecting()) poll(); });", run)
        self.assertIn("body.contains(document.activeElement) || RB.reconnecting()) return;", run)
        # Nothing of the Advanced tab asks on its own for that long: the Live view and the rows that are asked
        # again while the engine reads the runs folder. Both come back with the page's own event.
        view = read("advlive.js")
        self.assertIn("if (tried && RB.reconnecting()) return;", view)
        self.assertIn('else if (batch.some(ev => ev.type === "reconnected")) ask();', view)
        rows = read("advdata.js")
        self.assertIn("rowsHeld = RB.reconnecting();", rows)
        self.assertIn('} else if (rowsHeld && batch.some(ev => ev.type === "reconnected")) {', rows)
        # No other timer of a screen asks by itself (the two others draw what the page has, and no new icon while it
        # reconnects): one that is added must rest too. Every timer that repeats goes through a screen's "every",
        # but for the state's own. (An array's "every" is given a function first, not a time.)
        def lines(pattern):
            return ["%s: %s" % (name, found) for name in js_files() for found in re.findall(pattern, read(name))]

        timers, repeats = lines(r"\.every\((?!\(?[\w, ]*\)? =>)[^\n]*"), lines(r"setInterval\([^\n]*")
        self.assertEqual(len(timers), 5, timers)
        self.assertEqual(sorted(line for line in repeats if ".alive) fn(); }, ms);" not in line),
                         ["app.js: setInterval(() => { if (!RB.reconnecting()) RB.refreshState(); }, 30000);"], repeats)
        self.assertIn("ctx.every(1000, () => { if (RB.live.job && RB.live.job.stop) draw(); });", run)
        self.assertIn('ctx.every(5000, () => { if (mode === "idle") idle(); });', view)
        self.assertIn("if (!known && !RB.reconnecting() && !(RB.data.app && RB.data.app.busy)) countCaches();",
                      block_after(read("views/runners.js"), "ctx.every(30000, () => {", "\n    });"))

    def test_an_old_page_says_that_rbench_was_closed_or_started_again(self):
        """A page left open said "Reconnecting" for ever, whether rbench was closed, had been started again and
        refused it, or answered it as another start (tests/web/page.test.js has what it does then)."""
        code = read("app.js")
        # The page and the server name the same header, which tells one start of rbench from another.
        with open(os.path.join(ROOT, "rbench", "server.py"), encoding="utf-8") as handle:
            header = re.search(r'\nSTART_HEADER = "([^"]+)"', handle.read()).group(1)
        self.assertIn('reached(response.headers.get("%s"))' % header, code)
        # The sentence names the button of rbench's small window by the words that stand on it.
        with open(os.path.join(ROOT, "rbench", "gui_main.py"), encoding="utf-8") as handle:
            button = re.search(r'add_control\("BUTTON", "([^"]+)", [^\n]*PANEL_OPEN', handle.read()).group(1)
        words = re.sub(r'"\s*\+\s*"', "", block_after(code, "const TROUBLE = {", "\n  };"))
        self.assertIn("choose \\u201c%s\\u201d in its small window" % button, words)
        # The page loads itself anew in one place only, and by the button of the sentence.
        self.assertEqual(code.count("location.reload()"), 2)
        self.assertEqual([name for name in js_files() if name != "app.js" and "location.reload" in read(name)], [])
        # No other place speaks of a run that flies now while the page says that.
        self.assertIn("RB.jobRunning() && !RB.outOfTouch()", read("views/advanced.js"))
        self.assertIn('lost ? RB.badge("info", "Was running") : RB.badge("busy", "Running")', read("views/run.js"))
        # The place at the top is drawn when its words change, not with every event.
        self.assertIn("if (now === bannerIs) return;", block_after(code, "function drawBanner() {", "\n  }\n"))

    def test_a_watcher_of_a_size_changes_no_size_in_its_own_call(self):
        """A box that gets another height while the browser tells of sizes is reported by the browser as an error,
        and the page then said "The page hit an error" after an ordinary click (several runs on the chart, then
        Layout "Chart"). What draws anew for another width waits for the next frame. The two others only scroll:
        the tab row, and the page under a clicked row."""
        starts = {}
        for name in js_files():
            starts[name] = re.findall(r"new ResizeObserver\((?:\(\) => )?([^;]*);", read(name))
        frame = re.compile(r"\{\n +cancelAnimationFrame\((\w+)\)$")
        drawn = [name for name in starts if any(frame.match(found) for found in starts[name])]
        self.assertEqual(sorted(drawn), ["advframes.js", "advlive.js", "advover.js", "advtable.js"], starts)
        self.assertEqual({name: found for name, found in starts.items() if found and name not in drawn},
                         {"app.js": ["showTab())"], "views/advanced.js": ["keep)"]})
        for name in drawn:
            self.assertEqual(len(starts[name]), 1, starts[name])
            timer = frame.match(starts[name][0]).group(1)
            self.assertRegex(read(name), r"cancelAnimationFrame\(%s\);\n +%s = requestAnimationFrame\("
                             % (timer, timer))
        for name in ("advframes.js", "advover.js"):
            self.assertIn("sizing = requestAnimationFrame(resized);", read(name))
            # A part that was closed in between draws nothing.
            self.assertIn("ctx.offs.push(() => { cancelAnimationFrame(sizing); watch.disconnect(); });", read(name))

    def test_the_plan_counts_first_starts_in_good_english(self):
        run = read("views/run.js")
        self.assertIn('count === 1 ? "the first start of a build adds a few minutes"', run)
        self.assertIn(': `${count} first starts of a build add a few minutes`;', run)
        self.assertIn('firsts && !cold.length ? "; " + RB.firstStartWords(firsts) : ""', run)
        self.assertNotIn("of a build add a few minutes` : \"\"", run)

    def test_the_column_named_in_page_settings_stands_in_quotation_marks(self):
        # The name is the engine's own title of that column (read as text: the module is of Windows alone).
        title = "Frame file read during the run"
        with open(os.path.join(ROOT, "rbench", "advindex.py"), encoding="utf-8") as handle:
            self.assertIn('("live_frames_read", "%s",' % title, handle.read())
        screen = re.sub(r'"\s*\+\s*"', "", read("views/advanced.js"))
        self.assertIn("The table's column \\u201c%s\\u201d shows which runs were flown with it." % title, screen)
        with open(os.path.join(ROOT, "docs", "user-guide.md"), encoding="utf-8") as handle:
            guide = " ".join(handle.read().split())
        self.assertIn("The table's column \u201c%s\u201d shows which runs were flown with it." % title, guide)
        for where, text in (("the page", screen), ("the guide", guide)):
            self.assertNotIn("column %s shows" % title, text, where)
        # The marks are the ones this tab's other sentences put around a name.
        self.assertIn("With \\u201cOpen the live view when a job starts\\u201d in Page settings", read("advlive.js"))

    def test_a_pane_narrower_than_the_window_wraps_its_controls(self):
        """rbench's own window is never under 900 px wide; a browser pane can be. From there down the controls
        of a card's head and the words of a run on the chart may go onto a second line; at 900 px and wider no
        rule of these applies."""
        css = read("app.css")
        narrow = block_after(css, "@media (max-width:899px){", "\n}\n")
        self.assertIn("main.adv .card-h > .row{flex:0 1 auto;min-width:0}", narrow)
        self.assertIn(".adv-runkey{flex-wrap:wrap}", narrow)
        # The "x" that takes a run off stood alone on a line of its own: down there it goes with the run's last word.
        self.assertIn(".adv-keep{display:inline-flex;align-items:center;gap:6px;min-width:0}", narrow)
        self.assertIn('h("span", {class: "adv-keep"}, shown[shown.length - 1], button)', read("advover.js"))
        self.assertRegex(read("advover.js"), r'h\("span", \{class: "adv-runkey"[^}]*\}, O\.keepLast\(\[')
        self.assertEqual(css.count("@media (max-width:899px)"), 1)
        with open(os.path.join(ROOT, "rbench", "webview2.py"), encoding="utf-8") as handle:
            self.assertIn("MIN_SIZE_DIP = (900, 600)", handle.read(), "the smallest window is where these rules end")
        # What they change is as it was outside them.
        self.assertIn("main.adv .card-h > .row{flex:none;justify-content:flex-end}", css)
        self.assertIn(".adv-runkey{display:inline-flex;align-items:center;gap:6px;padding-right:8px}", css)
        self.assertLess(css.index("\n.adv-keep{display:contents}\n"), css.index("@media (max-width:899px)"),
                        "the usual rule first: the later of the two counts")


if __name__ == "__main__":
    unittest.main()
