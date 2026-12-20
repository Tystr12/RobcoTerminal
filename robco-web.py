#!/usr/bin/env python3
"""ROBCO NETNAVIGATOR - browse a pretend 1990s internet.

Nothing here touches the real internet. Every "web site" is a small HTML file in
~/robco-web/<host>/ (the built-in sites, replaced on each install) or in
~/my-web/<host>/ (YOUR sites: never touched by the installer, and checked first).
So you can write your own home page in real HTML and visit it here.

Keys:  Up/Down or Tab = move between links   Enter = follow   Left/Backspace = back
       Right = forward   PgUp/PgDn/Space = scroll   G = type an address   H = home
       D = bookmark this page   B = bookmarks   R = reload   I = images on/off
       M = modem speed   C = colours   V = view source   F1 = help   F3/Q = quit
"""
import curses
import html
import json
import os
import random
import re
import sys
import time
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote_plus, urljoin, urlsplit

from robco_ui import UI, bar_text

HERE = os.path.dirname(os.path.abspath(__file__))
MY_WEB = os.path.expanduser("~/my-web")
BASES = [MY_WEB, os.path.expanduser("~/robco-web"), os.path.join(HERE, "web"),
         os.path.join(HERE, "my-web-default")]   # last two: running straight from the unzipped folder
STATE_FILE = os.path.expanduser("~/.config/robco/web.json")
DL_DIR = os.path.expanduser("~/Downloads/robco-net")
HOME_URL = "http://www.robco.net/"
VERSION = "1.1"
# characters per second while a page "loads". Not real modem maths: tuned so a page
# takes a few seconds at 28.8K, like it felt in 1997.
SPEEDS = [("14.4K", 450), ("28.8K", 900), ("56K", 1800), ("T1", 0)]
COLOR_MODES = ["COLOR", "THEME"]

BUTTONS = [("back", "<==", "Back"), ("fwd", "==>", "Forward"), ("home", "/^\\", "Home"),
           ("reload", "(@)", "Reload"), ("images", "[#]", "Images"), ("open", "[>]", "Open"),
           ("marks", "<*>", "Bookmark"), ("source", "{ }", "Source"), ("stop", "(X)", "Stop")]
DIR_BUTTONS = [("What's New?", "http://www.robco.net/new.html"),
               ("What's Cool?", "http://www.robco.net/cool.html"),
               ("Destinations", "http://www.robco.net/destinations.html"),
               ("Net Search", "http://www.webseek.com/"),
               ("People", "http://www.pixelville.com/"),
               ("Software", "http://www.filebarn.com/")]
MENU = " File   Edit   View   Go   Bookmarks   Options   Directory   Window   Help"

THROB_IDLE = ["  .---.  ", " ( R N ) ", "  '---'  "]
THROB_SPOTS = [(0, 4), (0, 6), (1, 8), (2, 6), (2, 4), (2, 2), (1, 0), (0, 2)]

CURSES_COLORS = {"black": curses.COLOR_BLACK, "red": curses.COLOR_RED, "green": curses.COLOR_GREEN,
                 "yellow": curses.COLOR_YELLOW, "blue": curses.COLOR_BLUE,
                 "magenta": curses.COLOR_MAGENTA, "cyan": curses.COLOR_CYAN,
                 "white": curses.COLOR_WHITE}
COLOR_ALIASES = {"purple": "magenta", "fuchsia": "magenta", "aqua": "cyan", "teal": "cyan",
                 "lime": "green", "navy": "blue", "maroon": "red", "orange": "yellow",
                 "gold": "yellow", "silver": "white", "gray": "white", "grey": "white",
                 "olive": "yellow", "pink": "magenta"}

BRAIN = ["IT IS CERTAIN.", "WITHOUT A DOUBT.", "ASK AGAIN AFTER THE NEXT REBOOT.",
         "MY SENSORS SAY NO.", "OUTLOOK GOOD.", "REPLY HAZY. CHECK YOUR MODEM.",
         "THE BRAIN IS BUSY DEFRAGMENTING. TRY AGAIN.", "YES - IN DUE TIME.",
         "VERY DOUBTFUL.", "SIGNS POINT TO YES.", "DON'T COUNT ON IT.",
         "ONLY IF YOU SAVE FIRST.", "THE ANSWER IS 42. THE QUESTION WAS WRONG."]


# ------------------------------------------------------------------ state
def load_state():
    try:
        with open(STATE_FILE) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    st.setdefault("bookmarks", [["RobCo Net", HOME_URL],
                                ["WebSeek! Search", "http://www.webseek.com/"],
                                ["Ty's Home Page", "http://www.pixelville.com/siliconvalley/ty/"]])
    st.setdefault("counters", {})
    st.setdefault("guestbooks", {})
    st.setdefault("history", [])
    st.setdefault("visited", [])
    st.setdefault("speed", "28.8K")
    st.setdefault("colors", "COLOR")
    st.setdefault("images", True)
    st.setdefault("dialup", True)
    return st


def save_state(st):
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f, indent=1)
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass


# ------------------------------------------------------------------ urls and files
def norm_url(url):
    url = url.strip()
    if not url:
        return HOME_URL
    if url.startswith(("about:", "robco:")):
        return url
    if "://" not in url:
        url = "http://" + url
    p = urlsplit(url)
    host = p.netloc.lower()
    if host and "." not in host:
        host = "www." + host + ".com"       # typing "webseek" goes to www.webseek.com, like 1997
    path = p.path or "/"
    return f"http://{host}{path}" + (f"?{p.query}" if p.query else "")


def host_dirs(host):
    return [os.path.join(b, host) for b in BASES if os.path.isdir(os.path.join(b, host))]


def find_file(host, path):
    rel = path.lstrip("/")
    for d in host_dirs(host):
        cands = []
        if rel == "" or rel.endswith("/"):
            cands.append(os.path.join(d, rel, "index.html"))
        else:
            cands += [os.path.join(d, rel), os.path.join(d, rel + ".html"),
                      os.path.join(d, rel, "index.html")]
        for c in cands:
            real = os.path.realpath(c)
            if real.startswith(os.path.realpath(d)) and os.path.isfile(real):
                return real
    return None


def asset(kind, name):
    """_img/<name>.txt (ASCII art) or _files/<name> (downloadable files)."""
    name = os.path.basename(name)
    for b in BASES:
        p = os.path.join(b, kind, name + (".txt" if kind == "_img" else ""))
        if os.path.isfile(p):
            return p
    return None


_art_cache = {}


def load_art(name):
    """An ASCII picture. Several frames separated by a line '~~~' make it animated."""
    if name not in _art_cache:
        p = asset("_img", name)
        frames = None
        if p:
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    raw = f.read().rstrip("\n")
                frames = [fr.split("\n") for fr in re.split(r"\n~~~[^\n]*\n", raw)]
                h = max(len(fr) for fr in frames)
                w = max(len(line) for fr in frames for line in fr)
                frames = [[line.ljust(w) for line in fr] + [" " * w] * (h - len(fr)) for fr in frames]
            except OSError:
                frames = None
        _art_cache[name] = frames
    return _art_cache[name]


def all_pages():
    """Every page that exists: (url, path). Used by the search engine."""
    seen = set()
    for b in BASES:
        if not os.path.isdir(b):
            continue
        for host in sorted(os.listdir(b)):
            hd = os.path.join(b, host)
            if host.startswith("_") or not os.path.isdir(hd):
                continue
            for root, _dirs, files in os.walk(hd):
                for fn in files:
                    if not fn.endswith(".html"):
                        continue
                    rel = os.path.relpath(os.path.join(root, fn), hd).replace(os.sep, "/")
                    rel = rel[:-len("index.html")] if rel.endswith("index.html") else rel
                    url = f"http://{host}/{rel}"
                    if url not in seen:
                        seen.add(url)
                        yield url, os.path.join(root, fn)


# ------------------------------------------------------------------ page layout
class Line:
    __slots__ = ("segs", "align", "kind", "indent", "img", "row", "cost")

    def __init__(self, indent=0, align="left"):
        self.segs = []            # (text, style, focus id or None)
        self.align = align
        self.kind = "text"        # text / hr / img / marquee
        self.indent = indent
        self.img = None
        self.row = 0
        self.cost = 1

    def width(self):
        return sum(len(s[0]) for s in self.segs)


# style = (color, bold, underline, blink)
PLAIN = (None, False, False, False)


class Page(HTMLParser):
    """Turns a bit of HTML into wrapped lines for a given width. Knows the 1990s
    favourites: <center>, <font color>, <blink>, <marquee>, <hr>, <pre>, forms,
    plus <img src=x> for ASCII art, <counter> and <guestbook>."""

    def __init__(self, width, url, extras):
        super().__init__(convert_charrefs=True)
        self.W = max(20, width)
        self.url = url
        self.extras = extras      # counter value, guestbook entries, form values, images on
        self.lines = []
        self.focus = []           # dicts: kind link/input/submit, href, line, form, name...
        self.forms = []
        self.title = ""
        self.keywords = ""
        self.animated = False
        self.cur = None
        self.indent = 0
        self.align = ["left"]
        self.bold = self.ul = self.blink = self.pre = 0
        self.colors = []
        self.link = None
        self.form = None
        self.space = False
        self.in_title = self.skip = 0
        self.heading = None
        self.marquee = None
        self.lists = []
        self.pre_wrap = False
        self.newline()

    # ---- building lines
    def style(self):
        c = self.colors[-1] if self.colors else None
        if self.link is not None and c is None:
            c = "#link"
        return (c, self.bold > 0, self.ul > 0 or self.link is not None, self.blink > 0)

    def newline(self, force=False):
        if self.cur is not None and not self.cur.segs and not force and self.cur.kind == "text":
            self.cur.indent, self.cur.align = self.indent, self.align[-1]
            return
        self.cur = Line(self.indent, self.align[-1])
        self.lines.append(self.cur)
        self.space = False

    def para(self):
        """End the line and leave exactly one empty line before what comes next."""
        self.newline()
        if len(self.lines) >= 2 and (self.lines[-2].segs or self.lines[-2].kind != "text"):
            self.cur = Line(self.indent, self.align[-1])
            self.lines.append(self.cur)

    def put(self, text, style=None, fid=None):
        if style is None:
            style = self.style()
        if fid is None:
            fid = self.link
        segs = self.cur.segs
        if segs and segs[-1][1] == style and segs[-1][2] == fid:
            segs[-1] = (segs[-1][0] + text, style, fid)
        else:
            segs.append((text, style, fid))

    def room(self):
        return self.W - self.cur.indent - self.cur.width()

    def word(self, w, style=None, fid=None):
        need = len(w) + (1 if self.space and self.cur.segs else 0)
        if need > self.room() and self.cur.segs:
            self.newline()
        if self.space and self.cur.segs:
            self.put(" ", style, fid)
        while len(w) > self.room() and self.room() > 0:
            cut = self.room()
            self.put(w[:cut], style, fid)
            w = w[cut:]
            self.newline()
        self.put(w, style, fid)
        self.space = False

    def text(self, data):
        if self.skip:
            return
        if self.in_title:
            self.title += data
            return
        if self.marquee is not None:
            self.marquee.append(re.sub(r"\s+", " ", data))
            return
        if self.heading:
            data = data.upper() if self.heading == "h1" else data
        if self.pre:
            if getattr(self, "pre_start", False) and data.startswith("\n"):
                data = data[1:]           # like real HTML: a newline right after <pre> is dropped
            self.pre_start = False
            parts = data.split("\n")
            for i, part in enumerate(parts):
                if i:
                    self.newline(force=True)
                part = part.expandtabs(4)
                while self.pre_wrap and len(part) > self.room() > 0:
                    cut = self.room()           # source view: wrap long lines instead of cutting
                    self.put(part[:cut])
                    part = part[cut:]
                    self.newline(force=True)
                if part:
                    self.put(part[:max(0, self.room())])
            return
        for tok in re.split(r"(\s+)", data):
            if not tok:
                continue
            if tok.isspace():
                self.space = True
            else:
                self.word(tok)

    handle_data = text

    def add_focus(self, **kw):
        kw["line"] = len(self.lines) - 1
        self.focus.append(kw)
        return len(self.focus) - 1

    def hr(self):
        self.newline()
        self.cur.kind = "hr"
        self.newline(force=True)

    def image(self, a):
        name = (a.get("src") or "").rsplit("/", 1)[-1]
        name = re.sub(r"\.(gif|jpg|jpeg|png|bmp)$", "", name, flags=re.I)
        art = load_art(name) if name else None
        alt = a.get("alt") or name or "IMAGE"
        if not art or not self.extras.get("images", True):
            self.word(f"[{alt}]", (None, False, False, False) if self.link is None else None)
            if not art:
                return
            return
        if len(art[0]) == 1:              # a one-line picture (like NEW!) sits inside the text
            self.animated = self.animated or len(art) > 1
            self.word(art[0][0].strip(), ("yellow", True, False, len(art) > 1))
            return
        if len(art) > 1:
            self.animated = True
        self.newline()
        w = len(art[0][0])
        for r in range(len(art[0])):
            ln = self.cur
            ln.kind, ln.img, ln.row, ln.cost = "img", name, r, max(4, w // 2)
            ln.segs = [(" " * min(w, self.W), self.style(), self.link)]
            self.newline(force=True)

    def handle_starttag(self, tag, attrs):
        a = {k: (v if v is not None else "") for k, v in attrs}
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "title":
            self.in_title += 1
        elif tag == "meta" and a.get("name", "").lower() == "keywords":
            self.keywords = a.get("content", "")
        elif tag in ("b", "strong"):
            self.bold += 1
        elif tag in ("i", "em", "u", "cite"):
            self.ul += 1
        elif tag == "blink":
            self.blink += 1
            self.animated = True
        elif tag == "font":
            c = a.get("color", "").lower().lstrip("#")
            self.colors.append(COLOR_ALIASES.get(c, c) if c else (self.colors[-1] if self.colors else None))
        elif tag == "a" and "href" in a:
            href = a["href"]
            self.link = self.add_focus(kind="link", href=href)
        elif tag == "center":
            self.newline()
            self.align.append("center")
            self.cur.align = "center"
        elif tag in ("p", "div"):
            self.para()
            if a.get("align", "").lower() == "center":
                self.align.append("center")
                self.cur.align = "center"
                self._pushed = getattr(self, "_pushed", []) + [tag]
        elif tag == "br":
            self.newline(force=True)
        elif tag == "hr":
            self.hr()
        elif tag in ("h1", "h2", "h3", "h4"):
            self.para()
            self.heading = tag
            self.bold += 1
            self.colors.append("yellow" if tag in ("h1", "h2") else (self.colors[-1] if self.colors else None))
        elif tag in ("ul", "ol", "menu", "dir"):
            self.newline()
            self.lists.append([tag, 0])
            self.indent += 2
        elif tag == "li":
            self.newline()
            if self.lists:
                self.lists[-1][1] += 1
                mark = f"{self.lists[-1][1]}." if self.lists[-1][0] == "ol" else "*"
            else:
                mark = "*"
            self.put(mark + " ", PLAIN, None)
            self.space = False
        elif tag in ("blockquote", "dd"):
            self.newline()
            self.indent += 4
        elif tag == "dt":
            self.newline()
        elif tag == "pre":
            self.newline()
            self.pre += 1
            self.pre_start = True
            self.pre_wrap = "wrap" in a
        elif tag == "marquee":
            self.newline()
            self.marquee = []
        elif tag == "img":
            self.image(a)
        elif tag == "tr":
            self.newline()
        elif tag in ("td", "th"):
            if self.cur.segs:
                self.put("  ", PLAIN, None)
            if tag == "th":
                self.bold += 1
        elif tag == "form":
            self.newline()
            self.form = len(self.forms)
            self.forms.append({"action": a.get("action", ""), "fields": []})
        elif tag in ("input", "textarea"):
            self.form_input(tag, a)
        elif tag == "counter":
            n = self.extras.get("counter", 0)
            self.word("You are visitor number", PLAIN)
            self.space = True
            self.word(f" {n:07d} ", ("green", True, False, False))
        elif tag == "guestbook":
            self.guestbook()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in ("guestbook", "counter"):
            return

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self.in_title = max(0, self.in_title - 1)
        elif tag in ("b", "strong"):
            self.bold = max(0, self.bold - 1)
        elif tag in ("i", "em", "u", "cite"):
            self.ul = max(0, self.ul - 1)
        elif tag == "blink":
            self.blink = max(0, self.blink - 1)
        elif tag == "font" and self.colors:
            self.colors.pop()
        elif tag == "a":
            self.link = None
        elif tag == "center":
            if len(self.align) > 1:
                self.align.pop()
            self.newline()
        elif tag in ("p", "div"):
            pushed = getattr(self, "_pushed", [])
            if pushed and pushed[-1] == tag:
                pushed.pop()
                if len(self.align) > 1:
                    self.align.pop()
            self.newline()
        elif tag in ("h1", "h2", "h3", "h4"):
            self.bold = max(0, self.bold - 1)
            if self.colors:
                self.colors.pop()
            if tag == "h1" and self.cur.segs:
                w = self.cur.width()
                self.newline()
                self.put("=" * w, ("yellow", False, False, False), None)
            self.heading = None
            self.para()
        elif tag in ("ul", "ol", "menu", "dir"):
            if self.lists:
                self.lists.pop()
            self.indent = max(0, self.indent - 2)
            self.newline()
        elif tag in ("blockquote", "dd"):
            self.indent = max(0, self.indent - 4)
            self.newline()
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
            self.newline()
        elif tag == "marquee" and self.marquee is not None:
            text = " ".join(t.strip() for t in self.marquee if t.strip())
            self.marquee = None
            self.newline()
            self.cur.kind = "marquee"
            self.cur.segs = [(text, self.style(), None)]
            self.animated = True
            self.newline(force=True)
        elif tag == "th":
            self.bold = max(0, self.bold - 1)
        elif tag == "form":
            self.form = None
            self.newline()

    def form_input(self, tag, a):
        kind = a.get("type", "text").lower() if tag == "input" else "text"
        name = a.get("name", "")
        if self.form is None:
            self.form = len(self.forms)
            self.forms.append({"action": "", "fields": []})
        if kind == "hidden":
            self.forms[self.form]["fields"].append((name, a.get("value", "")))
            return
        if kind in ("submit", "button", "image"):
            label = a.get("value") or "Submit"
            fid = self.add_focus(kind="submit", form=self.form, label=label)
            self.word(f"[ {label} ]", ("white", True, False, False), fid)
            self.space = True
            return
        size = int(a.get("size") or a.get("cols") or 20) if (a.get("size") or a.get("cols") or "20").isdigit() else 20
        size = max(6, min(size, self.W - 4))
        key = (self.url, self.form, name)
        value = self.extras.get("values", {}).get(key, a.get("value", ""))
        fid = self.add_focus(kind="input", form=self.form, name=name, size=size, key=key)
        self.forms[self.form]["fields"].append((name, key))
        shown = value[-(size - 1):] if value else ""
        self.word("[" + shown.ljust(size, "_") + "]", ("white", False, False, False), fid)
        self.space = True

    def guestbook(self):
        entries = self.extras.get("guestbook", [])
        self.para()
        sign = self.add_focus(kind="link", href="robco:sign")
        self.align.append("center")
        self.newline()
        self.word(">> SIGN MY GUESTBOOK! <<", ("cyan", True, True, False), sign)
        self.align.pop()
        self.newline()
        for e in entries:
            self.para()
            self.word(f"{e.get('name', 'Anonymous')}", ("yellow", True, False, False))
            self.space = True
            self.word(f"wrote on {e.get('date', '')}:", PLAIN)
            self.newline()
            self.indent += 2
            self.newline()
            for tok in e.get("msg", "").split():
                self.space = True
                self.word(tok, PLAIN)
            self.indent -= 2
            self.newline()

    def finish(self):
        self.newline()
        while self.lines and not self.lines[-1].segs and self.lines[-1].kind == "text":
            self.lines.pop()
        for ln in self.lines:
            if ln.kind == "text":
                ln.cost = ln.width() + 1
            elif ln.kind == "hr":
                ln.cost = 2
        self.title = re.sub(r"\s+", " ", self.title).strip()
        return self


def page_text(src):
    """Title, keywords and plain text of an HTML file (for the search engine)."""
    title = re.search(r"<title>(.*?)</title>", src, re.I | re.S)
    kw = re.search(r'<meta\s+name="keywords"\s+content="([^"]*)"', src, re.I)
    body = re.sub(r"<(script|style|title)[^>]*>.*?</\1>", " ", src, flags=re.I | re.S)
    body = html.unescape(re.sub(r"<[^>]+>", " ", body))
    return (title.group(1).strip() if title else "", kw.group(1) if kw else "",
            re.sub(r"\s+", " ", body).strip())


# ------------------------------------------------------------------ the browser
class Browser:
    def __init__(self, ui):
        self.ui = ui
        self.st = load_state()
        self.back, self.fwd = [], []
        self.url = None
        self.src = ""
        self.page = None
        self.top = 0
        self.sel = -1
        self.values = {}
        self.extras = {}
        self.load_t0 = 0.0
        self.delay = 0.0
        self.loading = False
        self.status = ""
        self.hits = []
        self.buttons = []
        self.lay_w = None
        self.init_colors()
        try:
            curses.mousemask(curses.ALL_MOUSE_EVENTS)
            curses.mouseinterval(0)
        except curses.error:
            pass

    # ---- colours
    def init_colors(self):
        self.pairs = {}
        try:
            for i, (name, c) in enumerate(CURSES_COLORS.items()):
                curses.init_pair(40 + i, c, -1)
                self.pairs[name] = curses.color_pair(40 + i)
            curses.init_pair(49, curses.COLOR_BLACK, curses.COLOR_WHITE)
            self.pairs["#chrome"] = curses.color_pair(49)
        except curses.error:
            self.pairs = {}

    def attr_for(self, style, fid, visited=False):
        ui = self.ui
        color, bold, ul, _blink = style
        theme = self.st.get("colors") == "THEME" or not self.pairs
        if fid is not None and fid == self.sel:
            return ui.rev
        if color == "#link":
            if theme:
                a = ui.dim if visited else ui.attr
            else:
                a = self.pairs["magenta"] if visited else self.pairs["cyan"] | curses.A_BOLD
        elif color and not theme:
            a = self.pairs.get(color, self.pairs["white"])
        elif theme:
            a = ui.attr
        else:
            a = self.pairs["white"]
        if bold:
            a |= curses.A_BOLD
        if ul:
            a |= curses.A_UNDERLINE
        return a

    # ---- geometry
    def geom(self):
        H, W = self.ui.scr.getmaxyx()
        return H, W, 7, H - 9            # content starts at row 7, is H-9 rows tall

    # ---- loading pages
    def visit(self, url, push=True, instant=False):
        url = norm_url(url) if not url.startswith(("about:", "robco:")) else url
        if url.startswith("robco:"):
            self.action(url)
            return
        src, title = self.fetch(url)
        if src is None:
            return                        # an error dialog was shown; stay where we are
        if push and self.url and self.url != url:
            self.back.append((self.url, self.top))
            self.fwd = []
        self.url, self.src = url, src
        self.top, self.sel = 0, -1
        self.lay_w = None
        self.layout()
        if title and not self.page.title:
            self.page.title = title
        speed = dict(SPEEDS).get(self.st.get("speed"), 900)
        self.loading = not instant and speed > 0 and not url.startswith("about:")
        self.load_t0 = time.time()
        self.delay = random.uniform(0.5, 1.3) if self.loading else 0
        if url not in self.st["visited"]:
            self.st["visited"].append(url)
            self.st["visited"] = self.st["visited"][-500:]
        hist = self.st["history"]
        hist.append([self.page.title or url, url, time.strftime("%Y-%m-%d %H:%M")])
        self.st["history"] = hist[-60:]
        save_state(self.st)

    def fetch(self, url):
        """Return (html, title) or (None, None) after showing an error."""
        self.extras = {"images": self.st.get("images", True)}
        if url.startswith("about:"):
            return self.about(url[6:]), None
        p = urlsplit(url)
        host, path, q = p.netloc, p.path or "/", parse_qs(p.query)
        dyn = self.dynamic(host, path, q)
        if dyn is not None:
            return dyn, None
        if not host_dirs(host):
            self.alert(["NetNavigator is unable to locate the server:", "", f"  {host}", "",
                        "The server does not have a DNS entry.",
                        "Check the server name in the Location (URL)", "and try again."])
            return None, None
        f = find_file(host, path)
        if not f:
            return (f"<title>404 Not Found</title><h1>Not Found</h1>"
                    f"<p>The requested URL {html.escape(path)} was not found on this server.</p>"
                    f"<hr><p><i>Apache/1.2.4 Server at {html.escape(host)} Port 80</i></p>"
                    f'<p><a href="/">Go to the front page of {html.escape(host)}</a></p>'), None
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                src = fh.read()
        except OSError as e:
            return f"<title>Error</title><h1>Error</h1><p>{html.escape(str(e))}</p>", None
        if "<counter" in src.lower():
            c = self.st["counters"]
            start = re.search(r"<counter[^>]*start=\"?(\d+)", src, re.I)
            c[url] = c.get(url, int(start.group(1)) if start else 1000) + 1
            self.extras["counter"] = c[url]
        if "<guestbook" in src.lower():
            self.extras["guestbook"] = self.st["guestbooks"].get(url, [])
        return src, None

    def layout(self):
        H, W, top, ch = self.geom()
        width = W - 4
        if self.lay_w == width and self.page is not None:
            return
        self.extras["values"] = self.values
        self.extras["images"] = self.st.get("images", True)
        if self.url and "guestbook" in self.extras:
            self.extras["guestbook"] = self.st["guestbooks"].get(self.url, [])
        pg = Page(width, self.url, self.extras)
        try:
            pg.feed(self.src)
            pg.close()
        except Exception as e:  # a broken page must never crash the browser
            pg = Page(width, self.url, self.extras)
            pg.feed(f"<h1>Page error</h1><p>{html.escape(str(e))}</p>")
        self.page = pg.finish()
        self.lay_w = width
        if self.sel >= len(self.page.focus):
            self.sel = -1

    def revealed(self):
        """How many lines have 'arrived' so far."""
        pg = self.page
        if not self.loading:
            return len(pg.lines)
        t = time.time() - self.load_t0 - self.delay
        if t <= 0:
            return 0
        budget = t * dict(SPEEDS).get(self.st.get("speed"), 900)
        n = 0
        for ln in pg.lines:
            budget -= ln.cost
            if budget < 0:
                break
            n += 1
        if n >= len(pg.lines):
            self.loading = False
            self.status = ""
        return n

    # ---- dynamic sites
    def dynamic(self, host, path, q):
        if host == "www.webseek.com" and path.startswith("/search"):
            return self.search(q.get("q", [""])[0])
        if host == "www.askthebrain.com" and path.startswith("/ask"):
            ques = q.get("q", [""])[0].strip()
            if not ques:
                ans = "YOU MUST ASK A QUESTION, MORTAL."
            else:
                ans = BRAIN[sum(map(ord, ques.lower())) % len(BRAIN)]
            return (f"<title>The Brain Has Spoken</title><center><img src=brain alt='THE BRAIN'>"
                    f"<p>You asked: <i>{html.escape(ques)}</i></p>"
                    f"<h2><blink>{ans}</blink></h2>"
                    f"<p><a href='/'>Ask another question</a></p></center>")
        if host == "www.webring.org" and path.startswith("/ring"):
            ring = [u for u, _ in all_pages() if "ring-member" in self.read_raw(u)]
            pick = random.choice(ring) if ring else HOME_URL
            return (f"<title>WebRing</title><center><h2>Terminal Junkies WebRing</h2>"
                    f"<p>Taking you to a random site in the ring...</p>"
                    f"<p><a href='{pick}'>Click here if nothing happens</a></p></center>")
        return None

    def read_raw(self, url):
        p = urlsplit(url)
        f = find_file(p.netloc, p.path or "/")
        if not f:
            return ""
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return ""

    def search(self, query):
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1]
        out = ["<title>WebSeek! Results</title><center><img src=webseek alt='WebSeek!'>",
               "<form action='/search'><input name=q size=30 value='%s'> <input type=submit value='Seek!'></form></center><hr>"
               % html.escape(query, quote=True)]
        if not words:
            out.append("<p>Type some words and press Seek! to search the whole Web.</p>")
            return "".join(out)
        results = []
        for url, path in all_pages():
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    title, kw, body = page_text(fh.read())
            except OSError:
                continue
            hay_t, hay_k, hay_b = title.lower(), kw.lower(), body.lower()
            score = sum(hay_t.count(w) * 6 + hay_k.count(w) * 4 + hay_b.count(w) for w in words)
            if score:
                i = min((hay_b.find(w) for w in words if hay_b.find(w) >= 0), default=0)
                snip = body[max(0, i - 50): i + 110]
                results.append((score, url, title or url, snip))
        results.sort(reverse=True)
        out.append(f"<p><b>WebSeek! found {len(results)} documents matching "
                   f"<i>{html.escape(query)}</i></b> &nbsp; (searched 1,204,331 pages in 0.4 seconds)</p>")
        for n, (score, url, title, snip) in enumerate(results[:25], 1):
            rel = min(100, 40 + score * 6)
            out.append(f"<p>{n}. <a href='{html.escape(url, quote=True)}'>{html.escape(title)}</a> "
                       f"<font color=green>[{rel}%]</font><br>...{html.escape(snip)}...<br>"
                       f"<font color=green>{html.escape(url)}</font></p>")
        if not results:
            out.append("<p>No documents matched your query. Try fewer or different words,"
                       " or check your spelling.</p>")
        return "".join(out)

    def about(self, what):
        st = self.st
        if what == "bookmarks":
            rows = "".join(f"<li><a href='{html.escape(u, quote=True)}'>{html.escape(t)}</a></li>"
                           for t, u in st["bookmarks"])
            return ("<title>Bookmarks</title><h2>Ty's Bookmarks</h2>"
                    "<p>Press <b>D</b> on any page to add it. Press <b>Delete</b> on a bookmark here to remove it.</p>"
                    f"<ul>{rows or '<li>(none yet)</li>'}</ul>")
        if what == "history":
            rows = "".join(f"<li>{d} &nbsp; <a href='{html.escape(u, quote=True)}'>{html.escape(t)}</a></li>"
                           for t, u, d in reversed(st["history"]))
            return f"<title>History</title><h2>History</h2><ul>{rows}</ul>"
        if what == "help":
            return HELP_HTML
        if what == "blank":
            return "<title></title>"
        return (f"<title>About NetNavigator</title><center><img src=navigator alt='NetNavigator'>"
                f"<h1>RobCo NetNavigator {VERSION}</h1><p>Copyright (C) 2077 RobCo Industries.<br>"
                f"All rights reserved.</p><p>This software is licensed to: <b>{os.environ.get('USER', 'USER').upper()}</b></p>"
                f"<p>Modem: {st.get('speed')} &nbsp; Images: {'ON' if st.get('images') else 'OFF'}</p>"
                f"<p><a href='about:help'>Help</a> &nbsp; <a href='{HOME_URL}'>Home</a></p></center>")

    # ---- robco: actions (guestbook, downloads, ...)
    def action(self, url):
        p = urlsplit(url)
        what, q = p.path, parse_qs(p.query)
        if what == "sign":
            name = self.ui.prompt("YOUR NAME (FOR THE GUESTBOOK):", os.environ.get("USER", "").capitalize(), 40)
            if not name:
                return
            msg = self.ui.prompt("YOUR MESSAGE:", "", 240)
            if not msg:
                return
            gb = self.st["guestbooks"].setdefault(self.url, [])
            gb.insert(0, {"name": name, "msg": msg, "date": time.strftime("%d %b %Y")})
            save_state(self.st)
            self.reload(instant=True)
        elif what == "download":
            self.download(q.get("file", [""])[0], int(q.get("size", ["100"])[0] or 100))
        elif what == "home":
            self.visit(HOME_URL)

    def download(self, name, size_kb):
        name = os.path.basename(name)
        src = asset("_files", name) if name else None
        ui = self.ui
        H, W = ui.scr.getmaxyx()
        w, h = 60, 10
        y, x = (H - h) // 2, (W - w) // 2
        speed = dict(SPEEDS).get(self.st.get("speed"), 900)
        kbps = {0: 180.0, 450: 1.6, 900: 3.4, 1800: 6.2}.get(speed, 3.4)
        # fake sizes are 1990s-big, so the wait is shortened 8x to keep it fun
        total = max(1.5, size_kb / kbps / 8)
        t0 = time.time()
        ui.scr.timeout(100)
        done = False
        try:
            while True:
                el = time.time() - t0
                frac = min(1.0, el / total)
                jitter = kbps * random.uniform(0.85, 1.1)
                for j in range(h):
                    ui.put(y + j, x, " " * w)
                ui.box(y, x, h, w)
                ui.put(y, x + 2, " SAVING FILE ", ui.rev)
                ui.put(y + 2, x + 3, f"Saving: {name}"[:w - 6])
                ui.put(y + 3, x + 3, f"To:     {DL_DIR.replace(os.path.expanduser('~'), '~')}/"[:w - 6], ui.dim)
                ui.put(y + 5, x + 3, bar_text(frac, w - 12, ui.s.get("bar_style", "HASH"), True))
                left = max(0, total * 8 - el * 8)
                ui.put(y + 6, x + 3, f"{size_kb * frac:7.1f}K of {size_kb}K  at {jitter:4.1f}K/sec   "
                       f"Time left: {int(left // 60):02d}:{int(left % 60):02d}"[:w - 6], ui.dim)
                ui.put(y + 8, x + 3, "Esc = Cancel" if frac < 1 else "Done! Press any key", ui.dim)
                ui.scr.refresh()
                ch = ui.getch()
                if frac >= 1:
                    if not done:
                        done = True
                        ui.scr.timeout(-1)
                        continue
                    break
                if ch == 27:
                    self.status = "Transfer interrupted!"
                    return
        finally:
            ui.scr.timeout(ui.tmo)
        try:
            os.makedirs(DL_DIR, exist_ok=True)
            data = b"(This file was lost to a corrupted download in 2077.)\n"
            if src:
                with open(src, "rb") as f:
                    data = f.read()
            with open(os.path.join(DL_DIR, name or "download.txt"), "wb") as f:
                f.write(data)
            self.status = f"Saved {name} to {DL_DIR.replace(os.path.expanduser('~'), '~')}"
        except OSError as e:
            self.status = f"Could not save: {e}"

    # ---- navigation helpers
    def reload(self, instant=False):
        if not self.url:
            return
        top, sel = self.top, self.sel
        self.visit(self.url, push=False, instant=instant)
        if instant:
            self.top, self.sel = top, sel

    def go_back(self):
        if self.back:
            url, top = self.back.pop()
            self.fwd.append((self.url, self.top))
            self.visit(url, push=False, instant=True)
            self.top = top

    def go_fwd(self):
        if self.fwd:
            url, top = self.fwd.pop()
            self.back.append((self.url, self.top))
            self.visit(url, push=False, instant=True)
            self.top = top

    def open_location(self):
        u = self.ui.prompt("GO TO ADDRESS (e.g. www.webseek.com):", "", 200)
        if u:
            self.visit(u)

    def follow(self, fid):
        f = self.page.focus[fid]
        if f["kind"] == "link":
            href = f["href"]
            if href.startswith(("about:", "robco:")):
                self.visit(href)
            elif href.startswith("mailto:"):
                self.alert(["Your mail program is not configured.", "",
                            "Mail will be available in NetNavigator Gold."])
            else:
                self.visit(urljoin(self.url, href))
        elif f["kind"] == "input":
            cur = self.values.get(f["key"], "")
            v = self.ui.prompt(f"TYPE {f['name'].upper() or 'TEXT'}:", cur, 200)
            if v is None:
                return
            self.values[f["key"]] = v
            self.lay_w = None
            texts = [x for x in self.page.focus if x["kind"] == "input" and x["form"] == f["form"]]
            if len(texts) == 1:          # a lone search box submits on Enter, like a real one
                self.submit(f["form"])
        elif f["kind"] == "submit":
            self.submit(f["form"])

    def submit(self, form):
        fm = self.page.forms[form]
        parts = []
        for name, key in fm["fields"]:
            v = self.values.get(key, "") if isinstance(key, tuple) else key
            parts.append(f"{quote_plus(name)}={quote_plus(v)}")
        action = fm["action"] or self.url.split("?")[0]
        if action.startswith("robco:"):
            target = action + "?" + "&".join(parts)
        else:
            target = urljoin(self.url, action).split("?")[0] + "?" + "&".join(parts)
        self.visit(target)

    def visible_focus(self, n_rev):
        H, W, top, ch = self.geom()
        return [i for i, f in enumerate(self.page.focus)
                if self.top <= f["line"] < min(self.top + ch, n_rev)]

    def move(self, d, n_rev):
        """Up/Down: jump to the next link on screen, otherwise scroll (like Lynx)."""
        H, W, top, ch = self.geom()
        vis = self.visible_focus(n_rev)
        cands = [i for i in vis if (i > self.sel if d > 0 else (i < self.sel or self.sel < 0))]
        if self.sel not in vis:
            cands = vis
        if cands:
            self.sel = cands[0] if d > 0 else cands[-1]
            return
        self.scroll(d * 2, n_rev)

    def scroll(self, n, n_rev):
        H, W, top, ch = self.geom()
        self.top = max(0, min(self.top + n, max(0, n_rev - ch)))
        vis = self.visible_focus(n_rev)
        if self.sel not in vis:
            self.sel = vis[0] if (vis and n > 0) else (vis[-1] if vis else -1)

    def tab(self, d, n_rev):
        foc = [i for i, f in enumerate(self.page.focus) if f["line"] < n_rev]
        if not foc:
            return
        if self.sel in foc:
            i = foc.index(self.sel) + d
            self.sel = foc[i % len(foc)]
        else:
            self.sel = foc[0] if d > 0 else foc[-1]
        H, W, top, ch = self.geom()
        line = self.page.focus[self.sel]["line"]
        if line < self.top or line >= self.top + ch:
            self.top = max(0, min(line - ch // 3, max(0, n_rev - ch)))

    # ---- drawing
    def alert(self, lines):
        ui = self.ui
        H, W = ui.scr.getmaxyx()
        w = max(len(s) for s in lines) + 14
        h = len(lines) + 5
        y, x = (H - h) // 2, (W - w) // 2
        for j in range(h):
            ui.put(y + j, x, " " * w)
        ui.box(y, x, h, w)
        ui.put(y, x + 2, " NetNavigator Alert ", ui.rev)
        ui.put(y + 2, x + 2, " /!\\ ", ui.attr | curses.A_BOLD)
        for i, s in enumerate(lines):
            ui.put(y + 2 + i, x + 9, s)
        ui.put(y + h - 2, x + w // 2 - 4, "[  OK  ]", ui.rev)
        ui.scr.refresh()
        ui.scr.timeout(-1)
        ui.getch()
        ui.scr.timeout(ui.tmo)

    def draw(self):
        ui = self.ui
        scr = ui.scr
        scr.erase()
        H, W, ctop, ch = self.geom()
        if H < 20 or W < 64:
            ui.put(0, 0, "NETNAVIGATOR NEEDS AT LEAST 64x20 CHARACTERS")
            scr.refresh()
            return 0
        self.layout()
        now = time.time()
        n_rev = self.revealed()
        pg = self.page
        self.hits, self.buttons = [], []
        chrome = ui.rev
        # title bar
        title = f" RobCo NetNavigator - [{pg.title or self.url}]"
        ui.put(0, 0, " " * W, chrome)
        ui.put(0, 0, title[:W - 10], chrome)
        ui.put(0, W - 8, ui.clock().rjust(7), chrome)
        ui.put(1, 0, MENU[:W - 12], ui.dim)
        # toolbar
        x = 1
        for key, icon, label in BUTTONS:
            if x + 9 > W - 12:
                break
            off = (key == "back" and not self.back) or (key == "fwd" and not self.fwd) \
                or (key == "stop" and not self.loading)
            a = ui.dim if off else ui.attr
            ui.put(2, x + (9 - len(icon)) // 2, icon, a | (0 if off else curses.A_BOLD))
            ui.put(3, x + (9 - len(label)) // 2, label, a)
            self.buttons.append((2, 3, x, x + 8, key))
            x += 9
        # throbber (spins while loading)
        tx = W - 11
        for r, row in enumerate(THROB_IDLE):
            ui.put(1 + r, tx, row, ui.attr | curses.A_BOLD)
        if self.loading:
            k = int(now * 8)
            for j in range(3):
                yy, xx = THROB_SPOTS[(k + j * 3) % len(THROB_SPOTS)]
                ui.put(1 + yy, tx + xx, "*", ui.attr | curses.A_BOLD)
        # location bar
        lab = "Location: "
        ui.put(4, 1, lab, ui.dim)
        fw = W - len(lab) - 4
        ui.put(4, 1 + len(lab), (" " + (self.url or ""))[:fw].ljust(fw), ui.rev if False else ui.attr | curses.A_UNDERLINE)
        self.buttons.append((4, 4, 1, W - 2, "open"))
        # directory buttons
        x = 1
        for label, url in DIR_BUTTONS:
            t = f"[{label}]"
            if x + len(t) >= W - 1:
                break
            ui.put(5, x, t, ui.dim)
            self.buttons.append((5, 5, x, x + len(t) - 1, "dir:" + url))
            x += len(t) + 1
        ui.rule(6, 0, W)
        # content
        cw = W - 4
        for i in range(ch):
            li = self.top + i
            if li >= len(pg.lines):
                break
            y = ctop + i
            if li >= n_rev:
                break
            ln = pg.lines[li]
            if ln.kind == "hr":
                ui.put(y, 2, "-" * cw, ui.dim)
                continue
            if ln.kind == "marquee":
                text, style, _ = ln.segs[0]
                span = cw + len(text)
                off = int(now * 14) % max(1, span)
                start = cw - off
                for k, chr_ in enumerate(text):
                    xx = start + k
                    if 0 <= xx < cw:
                        ui.put(y, 2 + xx, chr_, self.attr_for(style, None))
                continue
            lw = ln.width()
            x0 = 2 + ln.indent
            if ln.align == "center":
                x0 = 2 + max(0, (cw - lw) // 2)
            if ln.kind == "img":
                art = load_art(ln.img)
                if art:
                    frame = art[int(now * 3) % len(art)] if len(art) > 1 else art[0]
                    row = frame[ln.row] if ln.row < len(frame) else ""
                    style, fid = ln.segs[0][1], ln.segs[0][2]
                    c = style[0] if style[0] not in (None, "#link") else None
                    a = self.attr_for((c or "white", style[1], False, False), None) if c or self.st.get("colors") != "THEME" else ui.attr
                    if fid is not None and fid == self.sel:
                        a = ui.rev
                    ui.put(y, x0, row[:cw], a)
                    if fid is not None:
                        self.hits.append((y, x0, x0 + len(row), fid))
                continue
            for text, style, fid in ln.segs:
                visited = False
                if fid is not None and pg.focus[fid]["kind"] == "link":
                    visited = urljoin(self.url, pg.focus[fid]["href"]) in self.st["visited"]
                a = self.attr_for(style, fid, visited)
                shown = text
                if style[3] and int(now * 2) % 2:
                    shown = " " * len(text)
                if x0 < W - 2:
                    ui.put(y, x0, shown[:max(0, W - 2 - x0)], a)
                if fid is not None:
                    self.hits.append((y, x0, x0 + len(text), fid))
                x0 += len(text)
        # scrollbar
        total = max(len(pg.lines), 1)
        if total > ch:
            th = max(1, ch * ch // total)
            tp = (ch - th) * self.top // max(1, total - ch)
            for i in range(ch):
                ui.put(ctop + i, W - 1, " " if tp <= i < tp + th else ":", ui.rev if tp <= i < tp + th else ui.dim)
        ui.rule(H - 2, 0, W)
        # status bar
        if self.loading:
            t = now - self.load_t0
            host = urlsplit(self.url).netloc or self.url
            if t < self.delay * 0.5:
                msg = f"Contacting host: {host}..."
            elif t < self.delay:
                msg = "Host contacted. Waiting for reply..."
            else:
                pct = int(100 * n_rev / max(1, len(pg.lines)))
                msg = f"Document: Received {pct}% of {max(1, len(self.src) // 1024)}K"
            frac = (n_rev / max(1, len(pg.lines)))
            ui.put(H - 1, 1, msg[:W - 30])
            ui.put(H - 1, W - 24, bar_text(frac, 20, ui.s.get("bar_style", "HASH")), ui.dim)
        else:
            msg = self.status
            if not msg and 0 <= self.sel < len(pg.focus):
                f = pg.focus[self.sel]
                if f["kind"] == "link":
                    href = f["href"]
                    msg = href if href.startswith(("about:", "robco:", "mailto:")) else urljoin(self.url, href)
                elif f["kind"] == "input":
                    msg = "Press Enter to type in this box"
                else:
                    msg = f"Press Enter to send the form ({f['label']})"
            ui.put(H - 1, 1, (msg or "Document: Done")[:W - 30])
            hint = f"{self.st.get('speed')}  F1=Help"
            ui.put(H - 1, W - len(hint) - 2, hint, ui.dim)
        scr.refresh()
        return n_rev

    def button(self, key, n_rev):
        if key == "back":
            self.go_back()
        elif key == "fwd":
            self.go_fwd()
        elif key == "home":
            self.visit(HOME_URL)
        elif key == "reload":
            self.reload()
        elif key == "images":
            self.st["images"] = not self.st.get("images", True)
            save_state(self.st)
            self.lay_w = None
            self.status = "Auto-load images: " + ("ON" if self.st["images"] else "OFF")
        elif key == "open":
            self.open_location()
        elif key == "marks":
            self.add_bookmark()
        elif key == "source":
            self.view_source()
        elif key == "stop":
            if self.loading:
                self.loading = False
                self.status = "Transfer interrupted!"
        elif key.startswith("dir:"):
            self.visit(key[4:])

    def add_bookmark(self):
        if not self.url or self.url.startswith("about:"):
            return
        if any(u == self.url for _t, u in self.st["bookmarks"]):
            self.status = "Already in your bookmarks"
            return
        self.st["bookmarks"].append([self.page.title or self.url, self.url])
        save_state(self.st)
        self.status = "Bookmark added: " + (self.page.title or self.url)

    def view_source(self):
        if not self.url:
            return
        src = self.src
        url = self.url
        self.back.append((self.url, self.top))
        self.fwd = []
        self.url = "about:source"
        self.src = f"<title>Source of: {html.escape(url)}</title><pre wrap>{html.escape(src)}</pre>"
        self.top, self.sel, self.lay_w, self.loading = 0, -1, None, False
        self.layout()

    def dialup(self):
        """The connect sequence, once per start. Any key skips it."""
        ui = self.ui
        speed = self.st.get("speed", "28.8K")
        if speed == "T1" or not self.st.get("dialup", True):
            return
        steps = [("ATZ", 0.4), ("OK", 0.3), ("ATDT 555-2077", 0.6), ("Dialing...", 1.4),
                 ("~~ eee-ooo-eee-ooo  kssshhhhhh  bong bong ~~", 1.3),
                 (f"CONNECT {speed.replace('.', '').replace('K', '00')}", 0.5),
                 ("Verifying user name and password...", 0.7), ("Logging on to RobCo Net...", 0.6),
                 ("Connected.", 0.3)]
        ui.scr.timeout(50)
        shown = []
        try:
            for text, wait in steps:
                shown.append(text)
                t_end = time.time() + wait
                while time.time() < t_end:
                    ui.scr.erase()
                    pos = ui.center(len(steps) + 6, 56)
                    if pos:
                        y, x = pos
                        ui.box(y, x, len(steps) + 6, 56)
                        ui.put(y, x + 2, " RobCo Dial-Up Networking ", ui.rev)
                        for i, s in enumerate(shown):
                            ui.put(y + 2 + i, x + 3, s[:50], ui.attr if i == len(shown) - 1 else ui.dim)
                        frac = len(shown) / len(steps)
                        ui.put(y + len(steps) + 3, x + 3, bar_text(frac, 50, ui.s.get("bar_style", "HASH")), ui.dim)
                        ui.put(y + len(steps) + 4, x + 3, "Any key = skip", ui.dim)
                    ui.scr.refresh()
                    if ui.getch() not in (-1, curses.KEY_RESIZE):
                        return
        finally:
            ui.scr.timeout(ui.tmo)

    def run(self):
        self.dialup()
        start = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else HOME_URL
        self.visit(start)
        try:
            self.loop()
        finally:
            save_state(self.st)

    def loop(self):
        ui = self.ui
        while True:
            n_rev = self.draw()
            busy = self.loading or (self.page and self.page.animated)
            ui.scr.timeout(110 if busy else 1000)
            ch = ui.getch()
            if ch == -1:
                continue
            if ch not in (curses.KEY_MOUSE,) and self.status and not self.loading:
                self.status = ""
            H, W, ctop, chh = self.geom()
            if ch in (curses.KEY_F3, ord("q"), ord("Q")):
                return
            if ch == curses.KEY_RESIZE:
                self.lay_w = None
            elif ch == 27:
                if self.loading:
                    self.loading = False
                    self.status = "Transfer interrupted!"
            elif ch == curses.KEY_DOWN:
                self.move(1, n_rev)
            elif ch == curses.KEY_UP:
                self.move(-1, n_rev)
            elif ch == 9:
                self.tab(1, n_rev)
            elif ch == curses.KEY_BTAB:
                self.tab(-1, n_rev)
            elif ch in (curses.KEY_NPAGE, ord(" ")):
                self.scroll(chh - 2, n_rev)
            elif ch == curses.KEY_PPAGE:
                self.scroll(-(chh - 2), n_rev)
            elif ch == curses.KEY_HOME:
                self.top, self.sel = 0, -1
            elif ch == curses.KEY_END:
                self.scroll(10 ** 6, n_rev)
            elif ch in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT) and 0 <= self.sel < len(self.page.focus) \
                    and self.page.focus[self.sel]["line"] < n_rev:
                self.follow(self.sel)
            elif ch == curses.KEY_RIGHT:
                self.go_fwd()
            elif ch in (curses.KEY_LEFT, curses.KEY_BACKSPACE, 127, 8):
                self.go_back()
            elif ch in (ord("g"), ord("G"), 12, ord("o"), ord("O")):
                self.open_location()
            elif ch in (ord("h"), ord("H")):
                self.visit(HOME_URL)
            elif ch in (ord("r"), ord("R")):
                self.reload()
            elif ch in (ord("b"), ord("B")):
                self.visit("about:bookmarks")
            elif ch in (ord("d"), ord("D"), 4):
                self.add_bookmark()
            elif ch in (ord("y"), ord("Y")):
                self.visit("about:history")
            elif ch in (ord("s"), ord("S"), ord("/")):
                self.visit("http://www.webseek.com/")
            elif ch in (ord("v"), ord("V")):
                self.view_source()
            elif ch in (ord("i"), ord("I")):
                self.button("images", n_rev)
            elif ch in (ord("m"), ord("M")):
                names = [s[0] for s in SPEEDS]
                cur = self.st.get("speed", "28.8K")
                self.st["speed"] = names[(names.index(cur) + 1) % len(names)] if cur in names else "28.8K"
                save_state(self.st)
                self.status = f"Modem speed: {self.st['speed']}"
            elif ch in (ord("c"), ord("C")):
                cur = self.st.get("colors", "COLOR")
                self.st["colors"] = COLOR_MODES[(COLOR_MODES.index(cur) + 1) % 2] if cur in COLOR_MODES else "COLOR"
                save_state(self.st)
                self.status = f"Page colours: {self.st['colors']}"
            elif ch == curses.KEY_F1:
                self.visit("about:help", instant=True)
            elif ch == ord("a") or ch == ord("A"):
                self.visit("about:", instant=True)
            elif ch == curses.KEY_DC and self.url == "about:bookmarks" and 0 <= self.sel < len(self.page.focus):
                href = self.page.focus[self.sel].get("href")
                self.st["bookmarks"] = [b for b in self.st["bookmarks"] if b[1] != href]
                save_state(self.st)
                self.reload(instant=True)
            elif ch == curses.KEY_MOUSE:
                self.mouse(n_rev)

    def mouse(self, n_rev):
        try:
            _id, mx, my, _z, bst = curses.getmouse()
        except curses.error:
            return
        if bst & getattr(curses, "BUTTON4_PRESSED", 0):
            self.scroll(-3, n_rev)
            return
        if bst & getattr(curses, "BUTTON5_PRESSED", 1 << 21):
            self.scroll(3, n_rev)
            return
        if not bst & (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED | curses.BUTTON1_RELEASED):
            return
        for y, x0, x1, fid in self.hits:
            if my == y and x0 <= mx < x1:
                self.sel = fid
                self.follow(fid)
                return
        for y0, y1, x0, x1, key in self.buttons:
            if y0 <= my <= y1 and x0 <= mx <= x1:
                self.button(key, n_rev)
                return


HELP_HTML = """<title>NetNavigator Help</title>
<h1>NetNavigator Help</h1>
<p>Welcome to the World Wide Web! Every site here lives on your own disk, so surf
as long as you like - no phone bill.</p>
<h3>Moving around</h3>
<pre>
  Up / Down        next or previous link on the screen (scrolls when there is none)
  Tab / Shift+Tab  next or previous link on the whole page
  Enter or Right   follow the link, or type into a form box
  Left / Backspace back           Right (no link)   forward
  PgUp / PgDn      scroll a screen (Space also scrolls down)
  Home / End       top / bottom of the page
  Mouse            click links and toolbar buttons (needs gpm on the console)
</pre>
<h3>Buttons</h3>
<pre>
  G   Go to an address (Open)      H   Home page
  R   Reload                       Esc Stop loading
  D   Add bookmark                 B   Show bookmarks
  Y   History                      S   WebSeek! search
  V   View the HTML source         A   About NetNavigator
  I   Images on / off              M   Modem speed (14.4K / 28.8K / 56K / T1)
  C   Page colours (COLOR / THEME) F3  Quit
</pre>
<h3>Make your own site</h3>
<p>Put an HTML file in <b>~/my-web/www.yoursite.com/index.html</b> and go to
<b>www.yoursite.com</b>. Your home page is already waiting at
<b>~/my-web/www.pixelville.com/siliconvalley/ty/index.html</b> - edit it and press R.</p>
<p>Supported tags: h1-h4 p br hr b i u center font color blink marquee pre ul ol li
a img (ASCII art from ~/robco-web/_img) form input and the special &lt;counter&gt;
and &lt;guestbook&gt; tags. Press V on any page to see how it was made.</p>
<p><a href="http://www.robco.net/">Back to RobCo Net</a></p>
"""


def main(scr):
    ui = UI(scr, timeout=1000)
    Browser(ui).run()


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
