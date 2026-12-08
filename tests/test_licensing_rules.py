"""The licensing and motion rules (folded in from the ui-moments reel).

The reel teaches one method and one caution: a UI interaction is built from
a known-good live example rather than invented, and anything copied from a
gallery keeps its own license (the gallery's own MIT covers its code, not
the examples and assets it shows). These rules carry that into the map the
agents read; nothing here is a code template.
"""
import subprocess
import sys

from wukala import rules


def test_the_new_areas_are_mapped():
    areas = set(rules.areas())
    assert "Motion" in areas and "Licensing" in areas
    assert {p.id for p in rules.PARTS} >= {"ui.motion", "assets.third_party"}


def test_motion_idea_loads_the_motion_rule_and_the_licensing_rules():
    idea = "موقع فيه حركات وأنيميشن للواجهة (tap و drag و loading)"
    parts = {p.id for p in rules.parts_for(idea)}
    assert "ui.motion" in parts
    build = rules.block_for("django", idea, "build")
    assert "motion.pattern.reference" in build
    # the motion part drags the licensing rules in: copying an example is
    # the very next step after picking one
    assert "license.check_before_copy" in build
    assert "license.example.own" in build
    design = rules.block_for("django", idea, "design")
    assert "motion.pattern.reference" in design


def test_copying_assets_loads_the_licensing_rules_without_motion():
    idea = "عايز أنسخ أيقونات من مكتبة مفتوح المصدر"
    parts = {p.id for p in rules.parts_for(idea)}
    assert "assets.third_party" in parts
    block = rules.block_for("django", idea, "review")
    assert "license.attribution.kept" in block
    assert "motion.pattern.reference" not in block


def test_licensing_rules_are_absent_from_an_idea_that_names_nothing():
    assert rules.block_for("django", "تطبيق لتتبع المصاريف اليومية", "build") == ""
    # M164: a landing page loads the vendored design skills, and still no
    # licensing rule, because the idea copies nothing.
    bakery = rules.block_for("django", "a landing page for a bakery", "build")
    assert "license." not in bakery


def test_every_licensing_rule_states_what_to_check():
    for rule in rules.by_area("Licensing"):
        assert "licen" in (rule.text + rule.why + rule.verify).lower(), rule.id
    for rule in rules.by_area("Motion"):
        assert rule.stages, rule.id


def test_the_cli_shows_the_map_and_the_new_area():
    mapped = subprocess.run(
        [sys.executable, "-m", "wukala", "rules", "--map"],
        capture_output=True, text=True, timeout=60,
    )
    assert mapped.returncode == 0, mapped.stderr
    assert "ui.motion" in mapped.stdout and "assets.third_party" in mapped.stdout
    listed = subprocess.run(
        [sys.executable, "-m", "wukala", "rules", "Licensing"],
        capture_output=True, text=True, timeout=60,
    )
    assert listed.returncode == 0, listed.stderr
    assert "license.check_before_copy" in listed.stdout
