"""S3: the home screen (D9, D42, AC4 unit part).

Plan: docs/specs/2026-11-29-web-app.plan.md, step S3.

Names these tests assume (the build must provide them):
  containers  class "home-signed-out"  the signed-out block (sign in, sign up,
                                       join with a code)
              class "home-phone"       signed-in phone options
              class "home-host"        signed-in host options
  links       sign in  -> /signin      sign up -> /signup
              join     -> /join, either <a href="/join"> or <form action="/join">
              "Join a game" -> /join
              "My characters" -> /characters
              "New character" -> /characters/new
              "Campaigns" -> /campaigns
              "Characters" -> /characters
              "Start a session" -> any link or button (target not fixed yet)
              /join, /characters, /characters/new and /campaigns do not exist
              yet (S6, S9...); these are their future paths.
  demo        a <button disabled> whose text has "Try a demo" and
              "coming soon" (D42), on the signed-out and the signed-in page.
  CSS         web/static/site/site.css switches the two signed-in blocks at
              700 px: at <= 700 px .home-host is display:none and .home-phone
              is shown; wider, .home-phone is display:none and .home-host is
              shown. Either a max-width: 700px or a min-width: 701px media
              query is accepted.

The browser check at 375x812 and 1440x900 is manual (QA verify).
"""
import pathlib
import re
import uuid
from html.parser import HTMLParser

import pytest

from conftest import signup

PASSWORD = "correct horse battery staple"
SITE_CSS = pathlib.Path(__file__).resolve().parents[1] / "static" / "site" / "site.css"

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
         "meta", "param", "source", "track", "wbr"}


# ── A tiny DOM (stdlib only; bs4 is not a site dependency) ───────────────────

class Node:
    def __init__(self, tag, attrs, parent=None):
        self.tag = tag
        self.attrs = {k: (v if v is not None else "") for k, v in attrs}
        self.parent = parent
        self.children = []
        self.text_parts = []

    @property
    def classes(self):
        return self.attrs.get("class", "").split()

    def text(self):
        out = list(self.text_parts)
        for c in self.children:
            out.append(c.text())
        return " ".join(" ".join(out).split())

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    def find_all(self, pred):
        return [n for n in self.walk() if pred(n)]

    def by_class(self, cls):
        return self.find_all(lambda n: cls in n.classes)


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", [])
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.cur)
        self.cur.children.append(node)
        if tag not in _VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.text_parts.append(data)


def parse(html):
    b = _Builder()
    b.feed(html)
    return b.root


def _one_block(dom, cls):
    blocks = dom.by_class(cls)
    assert blocks, f'no element with class "{cls}" on the page'
    return blocks[0]


def _link_to(block, path, label=None):
    """An <a href=path> (optionally whose text contains label) inside block."""
    def ok(n):
        if n.tag != "a" or n.attrs.get("href", "").split("?")[0].rstrip("/") != path.rstrip("/"):
            return False
        return label is None or label.lower() in n.text().lower()
    return block.find_all(ok)


def _join_entry(block):
    links = _link_to(block, "/join")
    forms = block.find_all(lambda n: n.tag == "form"
                           and n.attrs.get("action", "").split("?")[0].rstrip("/") == "/join")
    return links + forms


def _demo_buttons(dom):
    return dom.find_all(lambda n: n.tag == "button" and "try a demo" in n.text().lower())


def _email():
    return f"home-{uuid.uuid4().hex[:8]}@example.test"


def _signed_in_home(client):
    resp = signup(client, _email(), PASSWORD)
    assert resp.status_code in (200, 301, 302, 303), resp.status_code
    resp = client.get("/")
    assert resp.status_code == 200
    return parse(resp.get_data(as_text=True))


# ── Signed out ───────────────────────────────────────────────────────────────

def test_signed_out_home_offers_sign_in_sign_up_and_join(client):
    resp = client.get("/")
    assert resp.status_code == 200
    dom = parse(resp.get_data(as_text=True))
    block = _one_block(dom, "home-signed-out")
    assert _link_to(block, "/signin"), "signed-out block has no link to /signin"
    assert _link_to(block, "/signup"), "signed-out block has no link to /signup"
    assert _join_entry(block), "signed-out block has no join-with-a-code entry (/join)"


def test_signed_out_join_form_takes_a_code_if_it_is_a_form(client):
    dom = parse(client.get("/").get_data(as_text=True))
    block = _one_block(dom, "home-signed-out")
    forms = [n for n in _join_entry(block) if n.tag == "form"]
    for form in forms:
        assert form.find_all(lambda n: n.tag == "input" and n.attrs.get("name") == "code"), \
            "the /join form on the home page has no input named code"


def test_signed_out_home_has_no_host_options(client):
    dom = parse(client.get("/").get_data(as_text=True))
    assert not dom.by_class("home-host"), "host options shown to a signed-out visitor"


# ── Signed in ────────────────────────────────────────────────────────────────

def test_signed_in_home_has_phone_options(client):
    dom = _signed_in_home(client)
    phone = _one_block(dom, "home-phone")
    assert _link_to(phone, "/join", "Join a game"), '"Join a game" -> /join missing'
    assert _link_to(phone, "/characters", "My characters"), '"My characters" -> /characters missing'
    assert _link_to(phone, "/characters/new", "New character"), \
        '"New character" -> /characters/new missing'


def test_signed_in_home_has_host_options(client):
    dom = _signed_in_home(client)
    host = _one_block(dom, "home-host")
    assert _link_to(host, "/campaigns", "Campaigns"), '"Campaigns" -> /campaigns missing'
    assert _link_to(host, "/characters", "Characters"), '"Characters" -> /characters missing'
    start = host.find_all(lambda n: n.tag in ("a", "button")
                          and "start a session" in n.text().lower())
    assert start, '"Start a session" missing from the host options'


def test_signed_in_blocks_are_separate_containers(client):
    dom = _signed_in_home(client)
    phone = _one_block(dom, "home-phone")
    host = _one_block(dom, "home-host")
    assert "home-host" not in phone.classes and "home-phone" not in host.classes
    assert not phone.by_class("home-host") and not host.by_class("home-phone"), \
        "one option block is nested in the other, so CSS can't switch them"


def test_signed_in_home_hides_the_signed_out_block(client):
    dom = _signed_in_home(client)
    assert not dom.by_class("home-signed-out"), "sign in/up block shown to a signed-in user"


# ── Try a demo (D42) ─────────────────────────────────────────────────────────

def _assert_demo_button(dom):
    buttons = _demo_buttons(dom)
    assert buttons, 'no <button> with "Try a demo"'
    b = buttons[0]
    assert "disabled" in b.attrs, '"Try a demo" button is not disabled'
    assert "coming soon" in b.text().lower(), '"Try a demo" button is not labelled "coming soon"'


def test_try_a_demo_button_signed_out(client):
    _assert_demo_button(parse(client.get("/").get_data(as_text=True)))


def test_try_a_demo_button_signed_in(client):
    _assert_demo_button(_signed_in_home(client))


# ── The 700 px switch lives in site.css ──────────────────────────────────────

def _strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _blocks(css):
    """Top-level (prelude, body) pairs, braces balanced."""
    out, i, n = [], 0, len(css)
    while i < n:
        j = css.find("{", i)
        if j < 0:
            break
        prelude = css[i:j].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
            k += 1
        out.append((prelude, css[j + 1:k - 1]))
        i = k
    return out


def _display_for(rules, cls, current):
    """Apply rules in order; the last display declaration on a selector naming cls wins."""
    for prelude, body in rules:
        sels = [s.strip() for s in prelude.split(",")]
        if not any(re.search(r"\." + re.escape(cls) + r"(?![\w-])", s) for s in sels):
            continue
        for m in re.finditer(r"display\s*:\s*([^;}\s]+)", body):
            current = m.group(1).strip().lower()
    return current


def _cascade(width):
    css = _strip_comments(SITE_CSS.read_text(encoding="utf-8"))
    rules = []
    for prelude, body in _blocks(css):
        if prelude.startswith("@media"):
            mx = re.search(r"max-width\s*:\s*(\d+)px", prelude)
            mn = re.search(r"min-width\s*:\s*(\d+)px", prelude)
            if mx and width > int(mx.group(1)):
                continue
            if mn and width < int(mn.group(1)):
                continue
            if not (mx or mn):
                continue
            rules.extend(_blocks(body))
        elif not prelude.startswith("@"):
            rules.append((prelude, body))
    return rules


def test_site_css_has_a_700px_media_query():
    css = _strip_comments(SITE_CSS.read_text(encoding="utf-8"))
    assert re.search(r"@media[^{]*(max-width\s*:\s*700px|min-width\s*:\s*701px)", css), \
        "site.css has no 700 px media query for the home screen"


@pytest.mark.parametrize("width", [375, 700])
def test_narrow_screen_shows_phone_options_only(width):
    rules = _cascade(width)
    assert _display_for(rules, "home-host", "block") == "none", \
        f".home-host is not display:none at {width}px"
    assert _display_for(rules, "home-phone", "block") != "none", \
        f".home-phone is hidden at {width}px"


@pytest.mark.parametrize("width", [701, 1440])
def test_wide_screen_shows_host_options_only(width):
    rules = _cascade(width)
    assert _display_for(rules, "home-phone", "block") == "none", \
        f".home-phone is not display:none at {width}px"
    assert _display_for(rules, "home-host", "block") != "none", \
        f".home-host is hidden at {width}px"
