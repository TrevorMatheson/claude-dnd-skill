"""Generated art for the 6b look: campaign covers and character portraits.

No images are stored. A campaign's cover is one of a few drawn scenes, picked by
its setting (or, for "Write your own", by its name); a character's portrait is
its initial on a colour picked from its name. The same name always gets the
same look.
"""
import zlib

# Portrait colours: (background, letter). Dark enough for white page text
# around them, bright enough letters to read at 40 px.
PORTRAITS = (
    ("#5b2e12", "#ffb27a"),   # ember
    ("#1f2a5b", "#a9bbff"),   # night
    ("#173d24", "#8fe0a9"),   # pine
    ("#4a1d4f", "#f0b3f5"),   # orchid
    ("#4d3b0c", "#ffe08a"),   # gold
    ("#0f3d43", "#86e3ec"),   # tide
    ("#5a1f2b", "#ffadb9"),   # wine
)

# Cover scenes, keyed by campaign setting (campaigns/settings.py SETTINGS).
COVER_FOR_SETTING = {
    "classic": "peaks",
    "dark": "banner",
    "pirates": "sea",
    "frontier": "dunes",
    "city": "tower",
    "horror": "bloodmoon",
    "mythic": "temple",
}
COVERS = ("peaks", "banner", "sea", "dunes", "tower", "bloodmoon", "temple")


def _pick(name: str, n: int) -> int:
    return zlib.crc32((name or "").strip().lower().encode("utf-8")) % n


def portrait(name: str) -> dict:
    """{'bg', 'fg', 'initial'} for a character name."""
    bg, fg = PORTRAITS[_pick(name, len(PORTRAITS))]
    initial = next((ch for ch in (name or "").strip() if ch.isalnum()), "?").upper()
    return {"bg": bg, "fg": fg, "initial": initial}


def cover(setting: str | None, name: str) -> str:
    """The cover scene for a campaign."""
    return COVER_FOR_SETTING.get(setting or "") or COVERS[_pick(name, len(COVERS))]


def init_app(app):
    app.jinja_env.globals.update(portrait=portrait, cover_kind=cover)
