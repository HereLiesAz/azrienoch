"""Sanity-check the compiled variable font and its UFO masters.

Not a full test suite -- a fast, repeatable check of the basics that have
each broken this pipeline at least once during development: the fvar
axes matching what params.py declares, every master having the same
glyph set, and every glyph having identical contour/point topology
across all masters (the invariant gvar interpolation, and specifically
the SERF axis, depends on). Run after every build:

    python3 -m tools.designspace_build && python3 -m tools.validate_build
"""

from __future__ import annotations

import pathlib
import sys

import ufoLib2
from fontTools.ttLib import TTFont

from tools import params as P

HERE = pathlib.Path(__file__).resolve().parent.parent
SOURCES_DIR = HERE / "sources"
COMPILED_TTF = HERE / "fonts" / "variable" / "Azrienoch-VF.ttf"


def _fail(msg, errors):
    errors.append(msg)
    print("FAIL:", msg)


def check_fvar(errors):
    font = TTFont(str(COMPILED_TTF))
    axes = {a.axisTag: (a.minValue, a.defaultValue, a.maxValue) for a in font["fvar"].axes}
    expected = {
        axis["tag"]: (axis["minimum"], axis["default"], axis["maximum"]) for axis in P.AXES
    }
    for tag, exp in expected.items():
        got = axes.get(tag)
        if got != exp:
            _fail(f"fvar axis {tag}: expected {exp}, got {got}", errors)
    # Every INSTANCE_GRID point (every weight 100-900 at each width, serif
    # and grade stop) gets its own fvar named instance (see
    # designspace_build.py's own comment on why).
    expected_instances = len(P.INSTANCE_GRID)
    got_instances = len(font["fvar"].instances)
    if got_instances != expected_instances:
        _fail(
            f"fvar named instances: expected {expected_instances} (one per instance-grid point), "
            f"got {got_instances}",
            errors,
        )
    got_weights = {i.coordinates["wght"] for i in font["fvar"].instances}
    if got_weights != set(P.INSTANCE_WGHT_NAMES):
        _fail(f"fvar instance weights: expected {sorted(P.INSTANCE_WGHT_NAMES)}, got {sorted(got_weights)}", errors)
    got_serf = {i.coordinates["SERF"] for i in font["fvar"].instances}
    if got_serf != {P.SERF_MIN, P.SERF_MAX}:
        _fail(f"fvar instances must cover both sans and serif (SERF), got {sorted(got_serf)}", errors)
    return font


def check_features(font, errors):
    """tnum/pnum must survive the build: GSUB once vanished entirely."""
    if "GSUB" not in font:
        _fail("no GSUB table: OpenType features (tnum, pnum) are missing", errors)
        return
    tags = {r.FeatureTag for r in font["GSUB"].table.FeatureList.FeatureRecord}
    for tag in ("tnum", "pnum"):
        if tag not in tags:
            _fail(f"GSUB feature {tag!r} missing (have {sorted(tags)})", errors)


def check_glyph_sets_match(ufos, errors):
    glyph_sets = {name: set(ufo.keys()) for name, ufo in ufos.items()}
    reference_name, reference_set = next(iter(glyph_sets.items()))
    for name, glyphs in glyph_sets.items():
        if glyphs != reference_set:
            missing = reference_set - glyphs
            extra = glyphs - reference_set
            _fail(
                f"{name}: glyph set differs from {reference_name} "
                f"(missing {len(missing)}, extra {len(extra)})",
                errors,
            )


def check_topology_compatible(ufos, errors):
    reference_name, reference_ufo = next(iter(ufos.items()))
    for gname in reference_ufo.keys():
        ref_shape = [len(c) for c in reference_ufo[gname].contours]
        for name, ufo in ufos.items():
            if gname not in ufo:
                continue  # already reported by check_glyph_sets_match
            shape = [len(c) for c in ufo[gname].contours]
            if shape != ref_shape:
                _fail(
                    f"glyph {gname!r}: contour topology differs between "
                    f"{reference_name} {ref_shape} and {name} {shape}",
                    errors,
                )


def load_ufos():
    ufos = {}
    for wght, wdth, serf, grad in P.MASTER_GRID:
        name = P.style_name(wght, wdth, serf, grad)
        path = SOURCES_DIR / f"Azrienoch-{name}.ufo"
        ufos[name] = ufoLib2.Font.open(path)
    return ufos


def main():
    errors: list[str] = []
    ufos = load_ufos()
    print(f"loaded {len(ufos)} UFO masters")

    check_glyph_sets_match(ufos, errors)
    check_topology_compatible(ufos, errors)

    font = check_fvar(errors)
    check_features(font, errors)
    print(f"compiled font: {font['maxp'].numGlyphs} glyphs")

    if errors:
        print(f"\n{len(errors)} check(s) failed")
        sys.exit(1)
    print("all checks passed")


if __name__ == "__main__":
    main()
