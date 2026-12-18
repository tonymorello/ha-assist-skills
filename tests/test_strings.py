"""Every message the flow can show is written in strings.json.

A refusal whose key has no text renders as the key itself in the dialog, which
is how an integration looks unfinished. The keys are read out of the source so
the check follows the code rather than a hand-written list.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "ha_assist_skills"


def strings() -> dict:
    with open(COMPONENT / "strings.json", encoding="utf-8") as handle:
        return json.load(handle)


def referenced_keys() -> tuple[set[str], set[str], set[str]]:
    """(error keys, subentry abort reasons, entry abort reasons).

    Two shapes produce errors: a literal assigned to `error` before a skill form
    is re-shown, and a literal passed as the refusal reason to `_refuse`.
    Entry and subentry aborts live under different sections of strings.json, so
    the source is split at the subentry flow class.
    """
    source = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
    _, _, subentry_source = source.partition("class SkillSetSubentryFlow")
    entry_source = source[: len(source) - len(subentry_source)]

    errors = set(re.findall(r'error\s*=\s*"([a-z_]+)"', subentry_source))
    errors |= set(re.findall(r'_refuse\([^)]*?,\s*"([a-z_]+)"\s*\)', subentry_source))
    subentry_reasons = set(re.findall(r'async_abort\(reason="([a-z_]+)"', subentry_source))
    entry_reasons = set(re.findall(r'async_abort\(reason="([a-z_]+)"', entry_source))
    return errors, subentry_reasons, entry_reasons


def test_every_error_key_has_text():
    texts = strings()["config_subentries"]["skill_set"]["error"]
    errors, _, _ = referenced_keys()
    missing = sorted(errors - set(texts))
    assert not missing, f"refused without a message: {missing}"
    assert errors, "the flow refuses nothing — this test would be vacuous"


def test_every_abort_reason_has_text():
    texts = strings()["config_subentries"]["skill_set"]["abort"]
    _, reasons, _ = referenced_keys()
    missing = sorted(reasons - set(texts))
    assert not missing, f"aborted without a message: {missing}"


def test_no_unused_messages_lie_around():
    """An error nobody can trigger is a message drifting away from the code."""
    texts = set(strings()["config_subentries"]["skill_set"]["error"])
    errors, _, _ = referenced_keys()
    assert sorted(texts - errors) == []


def test_the_entry_strings_exist():
    config = strings()["config"]
    assert config["step"]["user"]["description"]
    _, _, entry_reasons = referenced_keys()
    assert entry_reasons == {"already_configured"}
    assert "already_configured" in config["abort"]


def test_english_matches_the_source_strings():
    """translations/en.json is a copy of strings.json, as HA expects."""
    with open(COMPONENT / "translations" / "en.json", encoding="utf-8") as handle:
        assert json.load(handle) == strings()


def test_the_form_fields_are_all_described():
    """A field with no label is a blank the human has to guess at."""
    subentry = strings()["config_subentries"]["skill_set"]
    for step in ("user", "add_skill", "skill_form", "edit_set"):
        form = subentry["step"][step]
        assert form["title"], step
        assert form["data"], step
        assert all(label.strip() for label in form["data"].values()), step


def test_no_angle_brackets_anywhere_in_the_strings():
    """Home Assistant's string validator rejects unclosed HTML tags."""
    raw = (COMPONENT / "strings.json").read_text(encoding="utf-8")
    assert "<" not in raw, "a tag in a translation string can fail the component load"


def test_placeholders_are_the_ones_the_flow_supplies():
    """A placeholder nothing fills shows up as braces in the dialog."""
    raw = json.dumps(strings()["config_subentries"]["skill_set"])
    used = set(re.findall(r"\{(\w+)\}", raw))
    assert used == {"slug", "reasons"}
    source = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
    for name in used:
        assert f'"{name}"' in source, f"{name} is asked for but never supplied"
