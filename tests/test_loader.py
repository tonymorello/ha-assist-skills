"""Tests for the bundle loader — pure filesystem, no HA runtime needed."""

from pathlib import Path

import pytest

from custom_components.ha_assist_skills.loader import (
    BundleError,
    load_bundles,
    parse_frontmatter,
)

GOOD_SKILL = """---
name: weather
description: Use when asked about weather. Answers from Open-Meteo directly.
---
# Weather
Procedure here.
"""


def make_bundle(root: Path, slug: str, skill: str, tool: str | None) -> Path:
    d = root / slug
    (d / "scripts").mkdir(parents=True)
    (d / "SKILL.md").write_text(skill)
    if tool is not None:
        (d / "tool.yaml").write_text(tool)
        # Bundles that declare a script ship it; tests add one unless the
        # case deliberately omits it.
        (d / "scripts" / "forecast.sh").write_text("#!/bin/sh\necho ok\n")
    return d


GOOD_TOOL = """name: weather_forecast
description: Fetch weather for lat/lon.
runtime: shell
script: scripts/forecast.sh
input_schema:
  latitude: Latitude
  longitude: Longitude
"""


def test_valid_bundle(tmp_path):
    make_bundle(tmp_path, "weather", GOOD_SKILL, GOOD_TOOL)
    bundles, errors = load_bundles(tmp_path)
    assert errors == []
    assert len(bundles) == 1
    b = bundles[0]
    assert b.tool_name == "weather_forecast"
    assert b.runtime == "shell"
    assert b.script_path.name == "forecast.sh"
    assert b.input_schema == {"latitude": "Latitude", "longitude": "Longitude"}
    assert b.skill.body.startswith("# Weather")


def test_knowledge_only_bundle_validated_not_registered(tmp_path):
    make_bundle(tmp_path, "household", GOOD_SKILL, None)
    bundles, errors = load_bundles(tmp_path)
    assert bundles == []
    assert errors == []


def test_missing_skill_md_is_an_error(tmp_path):
    (tmp_path / "broken").mkdir()
    bundles, errors = load_bundles(tmp_path)
    assert bundles == []
    assert any("broken" in e and "SKILL.md" in e for e in errors)


def test_missing_frontmatter_name_fails_loudly(tmp_path):
    make_bundle(
        tmp_path, "nosecret", "---\ndescription: x\n---\nbody\n", GOOD_TOOL
    )
    (tmp_path / "nosecret" / "scripts" / "forecast.sh").write_text("x")
    bundles, errors = load_bundles(tmp_path)
    assert bundles == []
    assert any("name" in e for e in errors)


def test_bad_runtime_fails(tmp_path):
    make_bundle(
        tmp_path,
        "bad",
        GOOD_SKILL,
        "runtime: rust\ncommand: cargo run\n",
    )
    bundles, errors = load_bundles(tmp_path)
    assert bundles == []
    assert any("runtime" in e for e in errors)


def test_missing_script_file_fails(tmp_path):
    make_bundle(tmp_path, "ghost", GOOD_SKILL, GOOD_TOOL)
    (tmp_path / "ghost" / "scripts" / "forecast.sh").unlink()
    bundles, errors = load_bundles(tmp_path)
    assert bundles == []
    assert any("does not exist" in e for e in errors)


def test_duplicate_tool_names_rejected(tmp_path):
    make_bundle(tmp_path, "a", GOOD_SKILL, GOOD_TOOL)
    make_bundle(tmp_path, "b", GOOD_SKILL, GOOD_TOOL)
    bundles, errors = load_bundles(tmp_path)
    assert len(bundles) == 1
    assert any("already used" in e for e in errors)


def test_inline_command_allowed_without_script(tmp_path):
    make_bundle(
        tmp_path, "inline", GOOD_SKILL, "runtime: shell\ncommand: curl -sf example.com\n"
    )
    bundles, errors = load_bundles(tmp_path)
    assert errors == []
    assert bundles[0].command.strip() == "curl -sf example.com"


def test_frontmatter_unclosed_raises():
    with pytest.raises(BundleError):
        parse_frontmatter("---\nname: x\ndescription: y\n")
