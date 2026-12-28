"""Every message the flow can show is written in strings.json.

A refusal whose key has no text renders as the key itself in the dialog, which
is how an integration looks unfinished. The keys are read out of the source so
the check follows the code rather than a hand-written list — for the entry form
and for the skill row.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "ha_assist_skills"


def strings() -> dict:
    with open(COMPONENT / "strings.json", encoding="utf-8") as handle:
        return json.load(handle)


def keys_by_class() -> dict[str, tuple[set[str], set[str]]]:
    """(error keys, abort reasons) per flow class, read from the source.

    Two shapes produce errors: a literal assigned to `error` before a form is
    re-shown (the skill row), and a literal inside `errors={"base": ...}` (the
    entry form). Neither is a list anyone maintains by hand.
    """
    source = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
    starts = [(m.group(1), m.start()) for m in re.finditer(r"^class (\w+)", source, re.M)]
    found: dict[str, tuple[set[str], set[str]]] = {}
    for index, (class_name, start) in enumerate(starts):
        end = starts[index + 1][1] if index + 1 < len(starts) else len(source)
        # Collapsed so a refusal written across several lines is still one call.
        chunk = " ".join(source[start:end].split())
        errors = set(re.findall(r'error\s*=\s*"([a-z_]+)"', chunk))
        errors |= set(re.findall(r'errors=\{"base":\s*"([a-z_]+)"', chunk))
        errors |= set(
            re.findall(r'_refuse(?:_with_reasons)?\([^()]{0,200}?,\s*"([a-z_]+)"', chunk)
        )
        # A registry check returns (key, text) and the caller shows the first.
        errors |= set(re.findall(r'\(\s*"([a-z][a-z_]{5,})",\s*f?"', chunk))
        aborts = set(re.findall(r'async_abort\(reason="([a-z_]+)"', chunk))
        found[class_name] = (errors, aborts)
    return found


def test_every_refusal_of_a_skill_has_text():
    errors = keys_by_class()["SkillSubentryFlow"][0]
    texts = strings()["config_subentries"]["skill"]["error"]
    missing = sorted(errors - set(texts))
    assert not missing, f"the skill form refuses without a message: {missing}"
    assert errors, "the skill form refuses nothing — this test would be vacuous"


def test_every_refusal_of_the_entry_form_has_text():
    errors = keys_by_class()["AssistSkillsConfigFlow"][0]
    texts = strings()["config"]["error"]
    missing = sorted(errors - set(texts))
    assert not missing, f"the entry form refuses without a message: {missing}"
    assert errors, "the entry form refuses nothing — this test would be vacuous"


def test_no_unused_messages_lie_around():
    """An error nobody can trigger is a message drifting away from the code."""
    by_class = keys_by_class()
    for class_name, section in (
        ("SkillSubentryFlow", strings()["config_subentries"]["skill"]["error"]),
        ("AssistSkillsConfigFlow", strings()["config"]["error"]),
    ):
        triggered = by_class[class_name][0]
        assert sorted(set(section) - triggered) == [], f"{class_name} has messages nothing triggers"


def test_no_abort_reason_without_text():
    for class_name, reasons in ((name, found[1]) for name, found in keys_by_class().items()):
        section = strings().get("config", {}).get("abort", {})
        subentry_section = strings()["config_subentries"]["skill"].get("abort", {})
        missing = sorted(reasons - set(section) - set(subentry_section))
        assert not missing, f"{class_name} aborts without a message: {missing}"


def test_the_form_fields_are_all_described():
    """A field with no label is a blank the human has to guess at."""
    entry = strings()["config_subentries"]["skill"]
    assert entry["entry_type"]
    assert entry["initiate_flow"]["user"]
    assert entry["initiate_flow"]["reconfigure"]
    for step, form in entry["step"].items():
        assert form["title"], f"skill/{step}"
        assert form["data"], f"skill/{step}"
        assert all(label.strip() for label in form["data"].values()), f"skill/{step}"
        assert form.get("data_description"), f"skill/{step}"
        for field in form["data"]:
            assert form["data_description"][field].strip(), f"skill/{step}: {field}"
        # Collapsed sections: the box's heading and its description are keys
        # the dialog reads under `sections.<name>`. There is no per-field
        # requirement inside a section: what the field's helper would be is
        # rendered by the field's selector element, and `ha-selector-action`
        # declares no `helper` property (verified against
        # ha-selector-action.ts, dev) — a helper written for it is computed
        # and thrown away. The only prose the box shows is its own
        # description, and it must carry the guidance.
        for section_name, section_form in (form.get("sections") or {}).items():
            assert section_form["name"].strip(), f"skill/{step}.{section_name}"
            assert section_form["description"].strip(), f"skill/{step}.{section_name}"
            # `data` must exist for every section.
            assert "data" in section_form, f"skill/{step}.{section_name}"

    bundle_form = strings()["config"]["step"]["user"]
    assert bundle_form["title"]
    assert bundle_form["description"]
    assert bundle_form["data"]["bundle_name"]


def test_the_grants_box_description_carries_the_naming_instructions():
    """`ha-selector-action` renders no helper, so the box's own description is
    the only place an author learns Rename and Add note exist. A copy edit
    that drops them leaves the feature undiscoverable."""
    for step, form in strings()["config_subentries"]["skill"]["step"].items():
        description = form["sections"]["capabilities"]["description"]
        for token in ("Rename", "Add note", "weather__get_forecasts"):
            assert token in description, f"skill/{step}"


def test_no_literal_braces_in_a_translation_value():
    """`localize()` parses a translation string as an ICU message, so a literal
    brace is read as an argument and the whole string renders as
    "Translation error: MALFORMED_ARGUMENT" — which is what a Jinja example in
    the procedure helper did (`{{ states(...) }}`), since `{ … }` looks like a
    placeholder to the parser. Home Assistant's own strings contain no literal
    braces; only the names the flow supplies may appear in braces."""
    allowed = {"slug", "reasons", "granted_by", "tools"}

    def values(node, path=""):
        if isinstance(node, str):
            yield path, node
        elif isinstance(node, dict):
            for key, value in node.items():
                yield from values(value, f"{path}.{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                yield from values(value, f"{path}[{index}]")

    for path, text in values(strings()):
        assert "{{" not in text and "}}" not in text, f"{path}: a literal brace"
        for found in re.finditer(r"\{(\W[^{}]*|[^{}]+)\}", text):
            name = found.group(1)
            assert name in allowed, f"{path}: '{found.group(0)}' is not a placeholder the flow supplies"


def test_field_helper_text_is_under_the_key_the_frontend_reads():
    """`show-dialog-sub-config-flow.ts` looks a field's helper up as
    `config_subentries.<type>.step.<step_id>.data_description.<field>` —
    singular. The plural key parses, renders nothing, and every field silently
    loses its guidance, which is exactly what happened to this integration's
    procedure helper until 0.5.6."""
    doc = strings()
    raw = json.dumps(doc)
    assert "data_descriptions" not in raw, "the frontend never reads the plural key"

    def steps(node, path=""):
        if isinstance(node, dict):
            if path.endswith(".step"):
                for step_id, step in node.items():
                    yield f"{path}.{step_id}", step
            for key, value in node.items():
                yield from steps(value, f"{path}.{key}")

    for path, step in steps(doc):
        named = step.get("data") or {}
        helpers = step.get("data_description") or {}
        for field in named:
            assert field in helpers, f"{path}: field '{field}' has a label and no helper text"


def test_english_matches_the_source_strings():
    """translations/en.json is a copy of strings.json, as HA expects."""
    with open(COMPONENT / "translations" / "en.json", encoding="utf-8") as handle:
        assert json.load(handle) == strings()


def test_no_angle_brackets_anywhere_in_the_strings():
    """Home Assistant's string validator rejects unclosed HTML tags."""
    raw = (COMPONENT / "strings.json").read_text(encoding="utf-8")
    assert "<" not in raw, "a tag in a translation string can fail the component load"


def test_placeholders_are_the_ones_the_flow_supplies():
    """A placeholder nothing fills shows up as braces in the dialog."""
    source = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")

    raw = json.dumps(strings()["config_subentries"])
    used = set(re.findall(r"\{(\w+)\}", raw))
    # The mirror box is gone; a placeholder nothing fills shows braces in
    # the dialog, so the set is exactly what the flow supplies.
    assert used == {"slug", "reasons", "granted_by"}, f"the row strings ask for {sorted(used)}"
    for name in used:
        assert f'"{name}"' in source, f"{name} is asked for but never supplied"

    config_raw = json.dumps(strings()["config"])
    assert set(re.findall(r"\{(\w+)\}", config_raw)) == set()


def test_the_stated_limits_are_the_limits_the_code_enforces():
    """A message that promises one limit while the code applies another is a
    trap: the human follows the message and the form refuses anyway."""
    from ha_assist_skills.const import (
        MAX_SKILL_BODY,
        MAX_SKILL_DESCRIPTION,
        MAX_SKILL_NAME,
        MAX_ACTIONS_PER_SKILL,
    )

    raw = json.dumps(strings())
    for limit in (MAX_SKILL_NAME, MAX_SKILL_DESCRIPTION, MAX_SKILL_BODY):
        assert f"{limit} characters" in raw, f"the {limit} limit is not stated anywhere"
    # The cap on capabilities is stated as a count, not a length.
    assert f"{MAX_ACTIONS_PER_SKILL} actions" in raw, "the grant cap is not stated anywhere"


def test_no_message_mentions_the_retired_group():
    """The picker layer — choosing a set while adding — is gone; text that
    still points at it describes a UI that no longer exists. "skill set" as
    the name of an entry is NOT a leftover: it is the visible term since
    2026-12-28 (Tony's decision), and the strings are expected to say it."""
    raw = json.dumps(strings()).lower()
    assert "skill set" in raw
    for word in ("into a set", "its set", "choose a set"):
        assert word not in raw, f"strings still say '{word}'"
