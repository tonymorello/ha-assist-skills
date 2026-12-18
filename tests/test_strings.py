"""Every message the flow can show is written in strings.json.

A refusal whose key has no text renders as the key itself in the dialog, which
is how an integration looks unfinished. The keys are read out of the source so
the check follows the code rather than a hand-written list, for both kinds of
row.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "ha_assist_skills"

STRINGS_KEY_BY_CLASS = {
    "SkillSetSubentryFlow": "skill_set",
    "SkillSubentryFlow": "skill",
}


def strings() -> dict:
    with open(COMPONENT / "strings.json", encoding="utf-8") as handle:
        return json.load(handle)


def keys_by_class() -> dict[str, tuple[set[str], set[str]]]:
    """(error keys, abort reasons) per flow class, read from the source.

    Two shapes produce errors: a literal assigned to `error` before a form is
    re-shown, and a literal passed as the refusal reason to `_refuse`.
    """
    source = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
    found: dict[str, tuple[set[str], set[str]]] = {}
    current = None
    for line in source.splitlines():
        match = re.match(r"class (\w+)", line)
        if match:
            current = match.group(1)
            found.setdefault(current, (set(), set()))
            continue
        if current is None:
            continue
        errors, aborts = found[current]
        errors |= set(re.findall(r'error\s*=\s*"([a-z_]+)"', line))
        errors |= set(re.findall(r'_refuse\([^)]*?,\s*"([a-z_]+)"\s*\)', line))
        aborts |= set(re.findall(r'async_abort\(reason="([a-z_]+)"', line))
    return found


def test_every_error_key_has_text():
    by_class = keys_by_class()
    for class_name, strings_key in STRINGS_KEY_BY_CLASS.items():
        errors = by_class[class_name][0]
        texts = strings()["config_subentries"][strings_key]["error"]
        missing = sorted(errors - set(texts))
        assert not missing, f"{class_name} refuses without a message: {missing}"
        assert errors, f"{class_name} refuses nothing — this test would be vacuous"


def test_no_unused_messages_lie_around():
    """An error nobody can trigger is a message drifting away from the code."""
    by_class = keys_by_class()
    for class_name, strings_key in STRINGS_KEY_BY_CLASS.items():
        texts = set(strings()["config_subentries"][strings_key]["error"])
        errors = by_class[class_name][0]
        assert sorted(texts - errors) == [], f"{strings_key} has messages nothing triggers"


def test_no_abort_reason_without_text():
    by_class = keys_by_class()
    for class_name, strings_key in STRINGS_KEY_BY_CLASS.items():
        reasons = by_class[class_name][1]
        section = strings()["config_subentries"][strings_key].get("abort", {})
        missing = sorted(reasons - set(section))
        assert not missing, f"{class_name} aborts without a message: {missing}"


def test_the_entry_strings_exist():
    config = strings()["config"]
    assert config["step"]["user"]["description"]
    entry_errors, entry_aborts = keys_by_class()["AssistSkillsConfigFlow"]
    assert entry_aborts == {"already_configured"}
    assert entry_errors == set()
    assert "already_configured" in config["abort"]


def test_english_matches_the_source_strings():
    """translations/en.json is a copy of strings.json, as HA expects."""
    with open(COMPONENT / "translations" / "en.json", encoding="utf-8") as handle:
        assert json.load(handle) == strings()


def test_the_form_fields_are_all_described():
    """A field with no label is a blank the human has to guess at."""
    for strings_key, entry in strings()["config_subentries"].items():
        assert entry["entry_type"], strings_key
        assert entry["initiate_flow"]["user"], strings_key
        assert entry["initiate_flow"]["reconfigure"], strings_key
        for step, form in entry["step"].items():
            assert form["title"], f"{strings_key}/{step}"
            assert form["data"], f"{strings_key}/{step}"
            assert all(label.strip() for label in form["data"].values()), f"{strings_key}/{step}"


def test_no_angle_brackets_anywhere_in_the_strings():
    """Home Assistant's string validator rejects unclosed HTML tags."""
    raw = (COMPONENT / "strings.json").read_text(encoding="utf-8")
    assert "<" not in raw, "a tag in a translation string can fail the component load"


def test_placeholders_are_the_ones_the_flow_supplies():
    """A placeholder nothing fills shows up as braces in the dialog."""
    source = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
    expected = {"skill_set": {"skills"}, "skill": {"slug", "reasons"}}
    for strings_key, allowed in expected.items():
        raw = json.dumps(strings()["config_subentries"][strings_key])
        used = set(re.findall(r"\{(\w+)\}", raw))
        assert used == allowed, f"{strings_key} asks for {sorted(used - allowed)}"
        for name in used:
            assert f'"{name}"' in source, f"{name} is asked for but never supplied"


def test_the_stated_limits_are_the_limits_the_code_enforces():
    """A message that promises one limit while the code applies another is a
    trap: the human follows the message and the form refuses anyway."""
    from ha_assist_skills.const import (
        MAX_SET_DESCRIPTION,
        MAX_SET_NAME,
        MAX_SKILL_BODY,
        MAX_SKILL_DESCRIPTION,
        MAX_SKILL_NAME,
    )

    raw = json.dumps(strings())
    for limit in (
        MAX_SET_NAME,
        MAX_SET_DESCRIPTION,
        MAX_SKILL_NAME,
        MAX_SKILL_DESCRIPTION,
        MAX_SKILL_BODY,
    ):
        assert f"{limit} characters" in raw, f"the {limit} limit is not stated anywhere"
