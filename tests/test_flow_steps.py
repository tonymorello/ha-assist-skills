"""The flow steps themselves, driven directly.

The schemas are checked in test_config_flow.py; this drives the code that runs
when the form is submitted. It exists because the first live run of the row
shape failed here, at the line that builds the stored data — a step path that
nothing but a submitted form reaches:

    AttributeError: 'Skill' object has no attribute 'set'

A subentry flow needs only `handler`, `source`, `context` and a hass whose
`config_entries` can look the entry up (core's `_get_entry` /
`_get_reconfigure_subentry`), so these run against a stub rather than a whole
Home Assistant.
"""

from __future__ import annotations

import asyncio

from conftest import FakeEntry, make_set, make_skill

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER

from ha_assist_skills.config_flow import SkillSubentryFlow
from ha_assist_skills.const import (
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SET,
    CONF_SLUG,
    MAX_SKILL_DESCRIPTION,
    SUBENTRY_TYPE_SKILL,
)


class StubConfigEntries:
    """The two lookups a subentry flow makes, plus the update it asks for."""

    def __init__(self, entry: FakeEntry) -> None:
        self._entry = entry
        self.updated: list[tuple[str, dict, str | None]] = []

    def async_get_known_entry(self, entry_id: str) -> FakeEntry:
        return self._entry

    def async_update_subentry(self, entry, subentry, *, data=None, title=None, unique_id=None):
        self.updated.append((subentry.subentry_id, dict(data) if data else {}, title))
        if data is not None:
            subentry.data = dict(data)
        if title is not None:
            subentry.title = title
        return True


class StubHass:
    def __init__(self, entry: FakeEntry) -> None:
        self.config_entries = StubConfigEntries(entry)


def skill_flow(entry: FakeEntry, *, source: str = SOURCE_USER, subentry_id: str | None = None):
    """A subentry flow as core would hand it to its step methods.

    `source` is read from the flow's context, which is where the manager puts
    it; `_get_reconfigure_subentry` reads the row id from the same place.
    """
    flow = SkillSubentryFlow()
    flow.handler = ("entry-1", SUBENTRY_TYPE_SKILL)
    flow.context = {"source": source}
    if subentry_id is not None:
        flow.context["subentry_id"] = subentry_id
    flow.hass = StubHass(entry)
    return flow


def one_set() -> FakeEntry:
    return FakeEntry({"s1": make_set("s1", title="Weather")})


GOOD = {
    CONF_SET: "s1",
    CONF_NAME: "Weather Today",
    CONF_DESCRIPTION: "Use when asked about today's weather.",
    CONF_BODY: "Read the weather entity.",
}


# --- adding ------------------------------------------------------------------


def test_adding_a_skill_stores_the_row_the_reader_needs():
    """The exact contract the reader depends on: the set id, the derived slug,
    and the two texts. This is the line that broke on the first live run."""
    result = asyncio.run(skill_flow(one_set()).async_step_user(dict(GOOD)))

    assert result["type"] == "create_entry"
    assert result["title"] == "Weather Today"  # the row shows the name
    assert result["data"][CONF_SET] == "s1"
    assert result["data"][CONF_SLUG] == "weather-today"
    assert result["data"][CONF_DESCRIPTION] == GOOD[CONF_DESCRIPTION]
    assert result["data"][CONF_BODY] == GOOD[CONF_BODY]
    # The name lives in the row title; storing it again is how the two drift.
    assert CONF_NAME not in result["data"]


def test_a_skill_can_be_added_without_any_set_and_says_so():
    """The dialog is reachable from the domain page before a set exists. The form
    stays open with its own message instead of an empty dropdown."""
    entry = FakeEntry({})
    result = asyncio.run(skill_flow(entry).async_step_user({**GOOD, CONF_SET: ""}))

    assert result["type"] == "form"
    assert result["errors"] == {"base": "unknown_set"}


def test_a_set_id_that_is_not_there_is_refused():
    """A hand-crafted or stale value cannot attach a skill to nothing."""
    result = asyncio.run(skill_flow(one_set()).async_step_user({**GOOD, CONF_SET: "gone"}))
    assert result["type"] == "form"
    assert result["errors"] == {"base": "unknown_set"}


def test_a_missing_field_is_named_by_that_field():
    """Each failure has its own message; a generic one would leave the human
    guessing which of the four boxes was wrong."""
    entry = one_set()
    for missing, reason in (
        (CONF_NAME, "name_required"),
        (CONF_DESCRIPTION, "description_required"),
        (CONF_BODY, "body_required"),
    ):
        user_input = {k: v for k, v in GOOD.items() if k != missing}
        result = asyncio.run(skill_flow(entry).async_step_user(user_input))
        assert result["type"] == "form", missing
        assert result["errors"] == {"base": reason}, missing
        assert result["description_placeholders"]["reasons"], missing


def test_a_description_over_the_cap_is_named_as_the_description():
    long_description = "x" * (MAX_SKILL_DESCRIPTION + 1)
    result = asyncio.run(
        skill_flow(one_set()).async_step_user({**GOOD, CONF_DESCRIPTION: long_description})
    )
    assert result["errors"] == {"base": "description_too_long"}


def test_a_name_already_used_in_the_set_is_refused():
    entry = FakeEntry(
        {
            "s1": make_set("s1", title="Weather"),
            "k1": make_skill("k1", "s1", "Weather Today", body="existing"),
        }
    )
    result = asyncio.run(skill_flow(entry).async_step_user(dict(GOOD)))
    assert result["errors"] == {"base": "skill_name_taken"}


def test_the_same_name_is_allowed_in_a_different_set():
    """Skills are unique within a set, not across the entry: two sets that each
    cover the same word are legitimate."""
    entry = FakeEntry(
        {
            "s1": make_set("s1", title="Weather"),
            "s2": make_set("s2", title="Garage"),
            "k1": make_skill("k1", "s1", "Weather Today", body="existing"),
        }
    )
    result = asyncio.run(
        skill_flow(entry).async_step_user({**GOOD, CONF_SET: "s2"})
    )
    assert result["type"] == "create_entry"


# --- editing ----------------------------------------------------------------


def test_editing_a_skill_rewrites_the_row_and_keeps_its_identity():
    entry = FakeEntry(
        {
            "s1": make_set("s1", title="Weather"),
            "k1": make_skill("k1", "s1", "Weather Today", body="old"),
        }
    )
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
    result = asyncio.run(
        flow.async_step_reconfigure(
            {**GOOD, CONF_NAME: "Weather Tomorrow", CONF_BODY: "Read tomorrow."}
        )
    )

    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    row = entry.subentries["k1"]
    assert row.title == "Weather Tomorrow"
    assert row.data[CONF_SLUG] == "weather-tomorrow"  # the identifier follows the name
    assert row.data[CONF_BODY] == "Read tomorrow."
    assert row.data[CONF_SET] == "s1"


def test_editing_moves_a_skill_to_another_set():
    """This is the whole of moving: no set is touched, only the row's field."""
    entry = FakeEntry(
        {
            "s1": make_set("s1", title="Weather"),
            "s2": make_set("s2", title="Garage"),
            "k1": make_skill("k1", "s1", "Recycling Day", body="Check the calendar."),
        }
    )
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
    asyncio.run(flow.async_step_reconfigure({**GOOD, CONF_SET: "s2", CONF_NAME: "Recycling Day"}))

    assert entry.subentries["k1"].data[CONF_SET] == "s2"


def test_an_edit_that_chooses_a_set_that_is_not_there_is_refused():
    entry = FakeEntry(
        {
            "s1": make_set("s1", title="Weather"),
            "k1": make_skill("k1", "s1", "Weather Today", body="old"),
        }
    )
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
    result = asyncio.run(flow.async_step_reconfigure({**GOOD, CONF_SET: "gone"}))
    assert result["type"] == "form"
    assert result["errors"] == {"base": "unknown_set"}
    # Nothing was written: a refusal leaves the row as it was.
    assert entry.subentries["k1"].data[CONF_BODY] == "old"


def test_editing_a_skill_does_not_take_its_own_slug_as_a_conflict():
    """Renaming to the same name is a no-op on the identifier, and saving an
    unchanged row must not refuse because the row itself holds that slug."""
    entry = FakeEntry(
        {
            "s1": make_set("s1", title="Weather"),
            "k1": make_skill("k1", "s1", "Weather Today", body="old"),
        }
    )
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
    result = asyncio.run(flow.async_step_reconfigure(dict(GOOD)))
    assert result["type"] == "abort"
