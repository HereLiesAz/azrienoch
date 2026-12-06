"""Builds one UFO per master in params.MASTER_GRID.

Glyph outlines are copied from the vendored Jost variable font
(see jost_source.py) at each master's (wght, wdth) -- not drawn from
scratch. Covers the basic Latin alphabet (A-Z, a-z), digits (0-9),
punctuation, Latin-1 Supplement, Latin Extended-A, and Cyrillic (no
Greek: Jost has almost none of it -- 4 codepoints total, confirmed
directly against its own cmap -- and sourcing it from a second donor
was tried and dropped by direct decision; see git history). Every
character in this set is a plain contour in vendored Jost (no
composites to decompose), confirmed directly rather than assumed.

Extending PAST plain extraction: `quirks.py`'s round-counter treatment
and `serifs.py`'s per-letter-class foot rules extend to accented
Latin variants too, via `params.base_letter` (NFD-decomposition-based:
'ē' resolves to 'e', 'ō' to 'o', etc.) -- an accented o/b/d/p/q/g gets
its counter reshaped to match plain 'o's the same way its base letter
does, and every accented letter grows serif feet at the same guide
lines its base letter would, rather than falling through to the
uppercase/digit baseline-only default. The same function also covers
nine lowercase Cyrillic letters confirmed by direct rendering to share
a plain Latin letter's structural class (а/е/э/о/с/м/р/у/х -- see
`params.py`'s own `_CYRILLIC_ANALOG`); every other Cyrillic letter has
no clean single-Latin-letter analog and is deliberately left
unclassified rather than forced into a wrong one. `quirks.py`'s
terminal-cut treatment covers the 18 c/e/s-based accented letters (via
`accent_marks.py`'s mark-splicing, see below) plus 3 r-based ones
directly. `kerning.py`, unlike the above, is NOT similarly scoped --
it already covers the full character set (see its own module
docstring).

Serif feet (the SERF axis) are detected ONCE per glyph, on a single
reference instance (wght=400, wdth=100, before any foot is applied --
see serifs.py), and the same fractional specs are then reapplied at
every master, scaled to that master's own glyph width -- never
redetected per master. Redetecting fresh at each master risks a
different foot count at different weights/widths (a flat run that's
long enough to count as a stem at one width might not be at another),
which would give different masters different topology and fail to
compile.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import ufoLib2
from fontTools.pens.recordingPen import RecordingPen

from . import accent_marks, arimo_source, jost_source, kern_derive, kerning, monospace, non_jost, params, quirks, ring_derived, serifs, single_story_a, stroke_balance

_ARIMO_CHARS = {"s"}
_RING_DERIVED_CHARS = {"c", "e"}

HERE = Path(__file__).resolve().parent.parent
SOURCES_DIR = HERE / "sources"

COPYRIGHT = (
    "Copyright 2020 The Jost Project Authors "
    "(https://github.com/indestructible-type). "
    "Copyright 2020 The Arimo Project Authors "
    "(https://github.com/googlefonts/arimo). "
    "Copyright 2026 The Azrienoch Project Authors."
)
LICENSE = (
    "This Font Software is licensed under the SIL Open Font License, "
    "Version 1.1. This license is available with a FAQ at: "
    "http://scripts.sil.org/OFL"
)
LICENSE_URL = "http://scripts.sil.org/OFL"

_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def _current_version() -> tuple[int, int, int]:
    """The MAJOR/MINOR/PATCH this build embeds -- `AZRIENOCH_VERSION`
    (the release workflow sets this to what `tools/next_version.py`
    computed) takes precedence, so a released build's binary matches its
    release tag exactly; otherwise falls back to the `VERSION` file
    as-is, for a local dev build outside CI."""
    raw = os.environ.get("AZRIENOCH_VERSION")
    if not raw:
        version_file = HERE / "VERSION"
        raw = version_file.read_text().strip() if version_file.exists() else "0.0.0"
    m = _VERSION_RE.fullmatch(raw.strip())
    if not m:
        raise ValueError(f"not a MAJOR.MINOR.PATCH version: {raw!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))

_DIGIT_NAMES = {
    "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
    "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine",
}
_SPACE_NAME = "space"

# Character set lives in params.py, not here -- kerning.py (which this
# module imports) needs the same set without importing this module
# back (a cycle).
CHARS = params.CHARS

_REFERENCE_WGHT, _REFERENCE_WDTH = 400, 100

_jost_name_map: dict[str, str] | None = None


def _glyph_name(ch: str) -> str:
    """The name this project's own UFO/TTF glyph gets for `ch`. Digits
    and space get their own conventional names (kept for backward
    compatibility with `kerning.py` and existing sources, which already
    key off "zero"/"a"/etc., not a literal "0"/" "); everything else
    reuses Jost's own glyph name for that character. Jost's own names
    are already safe, ASCII-only, standard glyph names (e.g. "Agrave",
    "uni0401") -- using the character itself as a glyph name instead
    (tried first) compiles fine as a UFO but fails at the very last
    TTF-writing step, where the 'post' table can't encode a non-Latin-1
    glyph name at all -- confirmed directly: fontmake errored trying to
    write "Ā" (U+0100) as a glyph name once this project's own
    character set grew past ASCII."""
    if ch == " ":
        return _SPACE_NAME
    if ch in _DIGIT_NAMES:
        return _DIGIT_NAMES[ch]
    if ch in params.NON_JOST:
        return f"uni{ord(ch):04X}"
    global _jost_name_map
    if _jost_name_map is None:
        _jost_name_map = jost_source.glyph_names_for_chars(params.JOST_CHARS)
    return _jost_name_map[ch]


def _contour_area(contour) -> float:
    xs = [p.x for p in contour.points]
    ys = [p.y for p in contour.points]
    return (max(xs) - min(xs)) * (max(ys) - min(ys))


def _o_inner_contour(o_glyph):
    """'o's two contours are its outer silhouette and its inner counter;
    the inner one is simply the smaller of the two by bounding-box area
    -- true for any letter 'o' by construction, no need for a general
    point-in-polygon test here."""
    return min(o_glyph.contours, key=_contour_area)


def _build_raw_glyphs(wght: int, wdth: int, grad: int = 0) -> ufoLib2.Font:
    """Extracts every glyph from Jost -- except 's', pulled from the
    vendored Arimo instead (see `arimo_source.py`: an open, metric-
    compatible Helvetica/Arial workalike, used because 's' is meant to
    read as Helvetica-derived, and actual Helvetica outline data is
    proprietary), and 'c'/'e', built directly from this master's own
    'o' (see `ring_derived.py`: a cut-open ring, guaranteeing their
    bowl/counter shape actually matches 'o's, not just an approximation
    of it) -- and applies the terminal-cut and round-counter
    modifications -- everything except serif feet. Arimo's own 's'
    terminal is close to horizontal but genuinely diagonal by design,
    so it goes through `apply_terminal_cuts`; 'c'/'e's terminals are
    built exactly horizontal by `ring_derived.py` and need no
    reorientation. V/W/M/v/w get uniform stroke thickness
    (`stroke_balance.py`) before anything else touches them.
    """
    font = ufoLib2.Font()
    jost_names = jost_source.glyph_names_for_chars(params.JOST_CHARS)
    for ch in params.JOST_CHARS:
        if ch in _RING_DERIVED_CHARS:
            continue
        glyph = font.newGlyph(_glyph_name(ch))
        glyph.unicodes = [ord(ch)]
        if ch in _ARIMO_CHARS:
            pen_value, width = arimo_source.extract(ch, wght, wdth, grad)
        else:
            pen_value, width = jost_source.extract(jost_names[ch], wght, wdth, grad)
        jost_source.replay(glyph.getPen(), pen_value)
        glyph.width = width

    vertex_overshoot = stroke_balance.vertex_overshoot(font["V"])
    for ch in params.JOST_CHARS:
        if ch not in _RING_DERIVED_CHARS:
            stroke_balance.apply(font[_glyph_name(ch)], vertex_overshoot)

    e_levels = ring_derived.e_levels(wght, wdth, grad)
    font["c"] = ring_derived.build_c_from_o(font["o"], e_levels)
    font["e"] = ring_derived.build_e_from_o(font["o"], e_levels)

    quirks.fix_y_crotch(font["y"])
    quirks.fix_six_nine_notch(font["six"])
    quirks.fix_six_nine_notch(font["nine"])

    for ch in params.JOST_CHARS:
        quirks.apply_terminal_cuts(font[_glyph_name(ch)])

    # Accented 'c'/'e'/'s' variants (see accent_marks.py): re-splice
    # Jost's own diacritic mark onto THIS project's own finished base
    # letter (after its terminal cut, above), replacing Jost's own
    # fused base+mark drawing wholesale -- otherwise every accented 'c'/
    # 'e'/'s' would carry Jost's own native shape for that letter
    # instead of this project's own ring-derived/Arimo-sourced one.
    for ch, base_ch in accent_marks.BASE_OF.items():
        if ch not in CHARS:
            continue
        base_glyph = font[_glyph_name(base_ch)]
        base_pen = RecordingPen()
        base_glyph.draw(base_pen)
        spliced = accent_marks.splice_mark(ch, wght, wdth, grad, base_pen.value)
        glyph = font[_glyph_name(ch)]
        glyph.clearContours()
        jost_source.replay(glyph.getPen(), spliced)
        glyph.width = base_glyph.width

    o_inner_points = _o_inner_contour(font["o"]).points
    for ch in params.JOST_CHARS:
        # Extends past the original 62: any accented Latin variant of
        # o/b/d/p/q/g (params.base_letter strips the diacritic) gets the
        # same counter-reshape as its base letter -- 'reshape_counter_to_o'
        # already matches purely by point-topology, not by name, so this
        # is just widening WHICH glyphs get offered to it, not new logic.
        # Non-Latin/unaccented characters (Cyrillic, digits, punctuation)
        # resolve to themselves and are skipped unless already a base name.
        if params.base_letter(ch) not in quirks.ROUND_COUNTER_GLYPHS:
            continue
        quirks.reshape_counter_to_o(font[_glyph_name(ch)], o_inner_points)

    # 'a' is single-story, built directly from 'd's own (by now fully
    # finalized -- counter already reshaped to 'o's own) outline, per the
    # project owner's direction, rather than kept as Jost's own separately
    # drawn 'a' (which happens to already be single-story too, but isn't
    # literally 'd' with a shortened stem the way this project wants it).
    font["a"] = single_story_a.build_from_d(font["d"], params.X_HEIGHT)

    # Letter redraws derived from other letters' own finished outlines
    # (see quirks.py): S rotated 180 degrees; J takes g's full descender
    # curl; q takes j's curl mirrored; y is u with g's descender. Order
    # matters: J and y read g/u/j as they stand now, q reads j, and none
    # of them are read by anything later in this function. Y stays Jost's.
    quirks.rotate_180(font["S"])
    quirks.build_J_from_g(font["J"], font["g"])
    quirks.curl_q_from_j(font["q"], font["j"])
    quirks.build_y_from_u_and_g(font["y"], font["u"], font["g"])
    quirks.match_Q_tail_to_R(font["Q"], font["R"])

    # Everything Jost has is finished. The rest is built from it.
    non_jost.build(font, _glyph_name, wght, wdth, grad)

    return font


_serif_reference_cache: dict[str, tuple[list[dict], dict[str, float]]] | None = None


def _serif_reference() -> dict[str, tuple[list[dict], dict[str, float]]]:
    """The {char: (foot_specs, guides)} cache, built once from the
    reference instance (see module docstring)."""
    global _serif_reference_cache
    if _serif_reference_cache is not None:
        return _serif_reference_cache
    reference_font = _build_raw_glyphs(_REFERENCE_WGHT, _REFERENCE_WDTH)
    cache = {}
    for ch in CHARS:
        glyph = reference_font[_glyph_name(ch)]
        if not glyph.contours or ch in params.LOGIC:
            # 'space' (and any other whitespace-only glyph) has no ink
            # to grow a foot on at all.
            cache[ch] = ([], {})
            continue
        min_y = min(p.y for c in glyph.contours for p in c.points)
        guides = serifs.guides_for(ch, min_y)
        specs = serifs.detect_feet(glyph, guides, ch)
        cache[ch] = (specs, guides)
    _serif_reference_cache = cache
    return cache


# Default digits are proportional (Jost's); the fullwidth digits U+FF10-FF19
# are its tabular set. `tnum` swaps to them and `pnum` swaps back.
_DIGITS = "zero one two three four five six seven eight nine".split()
_FEATURES = (
    "feature tnum {\n"
    + "".join(f"    sub {d} by uniFF1{i};\n" for i, d in enumerate(_DIGITS))
    + "} tnum;\n"
    "feature pnum {\n"
    + "".join(f"    sub uniFF1{i} by {d};\n" for i, d in enumerate(_DIGITS))
    + "} pnum;\n"
)


def build_master_ufo(wght: int, wdth: int, serf: int, grad: int = 0) -> Path:
    mono = wdth == params.WDTH_MONO
    # The Mono master is the Condensed one, fitted into a fixed cell below.
    font = _build_raw_glyphs(wght, params.WDTH_CONDENSED if mono else wdth, grad)
    font.info.unitsPerEm = params.UPM
    font.info.ascender = params.ASCENDER
    font.info.descender = params.DESCENDER
    font.info.capHeight = params.CAP_HEIGHT
    font.info.xHeight = params.X_HEIGHT
    font.info.familyName = "Azrienoch"
    # A human name ("Regular", "Black Slab", ...), not `style_name`'s
    # technical `Wght900_Wdth75_Serf100` (still used for the UFO's own
    # folder name below) -- the DEFAULT master's `font.info` gets copied
    # into the compiled variable font's base name table (nameID 1/2/16/
    # 17) via its SourceDescriptor's `copyInfo=True`, so a technical
    # styleName here leaked straight into the font's actual family/style
    # name -- confirmed by dumping the compiled font's name table and
    # finding "Azrienoch Wght400_Wdth100_Serf0" where "Azrienoch"/
    # "Regular" belonged.
    font.info.styleName = params.instance_style_name(wght, wdth, serf, grad)
    # `head.fontRevision` (what versionMajor/versionMinor become) is only
    # Major.Minor, a single fixed-point number -- there's no third field
    # for PATCH, so it's folded into the fraction as MINOR*100+PATCH
    # (fine as long as MINOR stays a single digit, true for the
    # foreseeable future). `openTypeNameVersion` carries the real
    # MAJOR.MINOR.PATCH string, unambiguous, in the name table -- see
    # `next_version.py` for how a release's own version is decided.
    major, minor, patch = _current_version()
    font.info.versionMajor, font.info.versionMinor = major, minor * 100 + patch
    font.info.openTypeNameVersion = f"Version {major}.{minor}.{patch}"
    # A distributed .ttf carries its own copyright/license -- OFL clause 2
    # requires each copy to include the license, and a copy of the raw
    # binary distributed apart from this repo's OFL.txt would otherwise
    # have nothing machine-readable to point to.
    font.info.copyright = COPYRIGHT
    font.info.openTypeNameLicense = LICENSE
    font.info.openTypeNameLicenseURL = LICENSE_URL

    reference = _serif_reference()
    stem_upper, stem_lower = serifs.stem_width(font["I"]), serifs.stem_width(font["l"])
    for ch in CHARS:
        specs, guides = reference[ch]
        stem_w = stem_upper if params.base_letter(ch).isupper() else stem_lower
        serifs.apply_feet(font[_glyph_name(ch)], specs, guides, serf, stem_w)
        if ch == "7":
            serifs.apply_seven_dash(font[_glyph_name(ch)], serf, serifs.crossbar_size(font["f"]))

    if mono:
        # One fixed advance for every glyph; no kerning at this end of the axis.
        monospace.apply(font)
    else:
        # Kerning: derived from this master's own finished outlines (see
        # kern_derive.py); Jost's donor table only fills pairs outside the base
        # letter set.
        final = kern_derive.inherit(kern_derive.derive(font, wdth), kerning.pairs_for(wdth))
        for (left, right), value in final.items():
            font.kerning[(left, right)] = value

    font.features.text = _FEATURES
    path = SOURCES_DIR / f"Azrienoch-{params.style_name(wght, wdth, serf, grad)}.ufo"
    font.save(path, overwrite=True)
    return path


def build_all() -> list[Path]:
    SOURCES_DIR.mkdir(parents=True, exist_ok=True)
    return [build_master_ufo(wght, wdth, serf, grad) for wght, wdth, serf, grad in params.MASTER_GRID]


if __name__ == "__main__":
    for p in build_all():
        print(p)
