"""The housekeeping that runs beside the registry: flattening and the API id.

These are the paths that touch real storage, so they are exercised against a
config-entry stand-in that records what was asked for. A real Home Assistant is
not needed: the helpers call the sync config-entry callbacks only.
"""

from __future__ import annotations

import asyncio
from types import MappingProxyType

from conftest import FakeEntry, legacy_set_row, legacy_skill_pointing_at_a_set, make_skill, skill_dict

from ha_assist_skills import _ensure_api_id, _migrate_entry_shape
from ha_assist_skills.const import (
    CONF_API_ID,
    CONF_SET,
    CONF_SKILLS,
    DOMAIN,
    SUBENTRY_TYPE_SKILL,
)


class RecordingConfigEntries:
    """The config-entry callbacks the housekeeping uses, recorded."""

    def __init__(self, entries: list | None = None) -> None:
        # `async_entries(domain)` is how core exposes the list; `ConfigEntries`
        # has no `.entries` attribute, which is what the first live run hit.
        self._entries = entries if entries is not None else []
        self.added: list = []
        self.removed: list[str] = []
        self.updated: list = []
        self.entry_updates: list = []

    def async_entries(self, domain: str | None = None) -> list:
        return [
            entry
            for entry in self._entries
            if domain is None or entry.domain == domain
        ]

    def async_add_subentry(self, entry, subentry) -> bool:
        self.added.append(subentry)
        entry.subentries[subentry.subentry_id] = subentry
        return True

    def async_remove_subentry(self, entry, subentry_id) -> bool:
        entry.subentries.pop(subentry_id, None)
        self.removed.append(subentry_id)
        return True

    def async_update_subentry(self, entry, subentry, *, data=None, title=None) -> bool:
        self.updated.append((subentry.subentry_id, data, title))
        if data is not None:
            subentry.data = dict(data)
        if title is not None:
            subentry.title = title
        return True

    def async_update_entry(self, entry, *, data=None) -> bool:
        self.entry_updates.append(data)
        if data is not None:
            entry.data = dict(data)
        return True


class StubHass:
    def __init__(self, entries: list | None = None) -> None:
        self.config_entries = RecordingConfigEntries(entries)


# --- the id an assistant stores ----------------------------------------------


def test_an_entry_is_given_an_id_derived_from_its_title():
    hass = StubHass()
    entry = FakeEntry(title="Weather")

    api_id = _ensure_api_id(hass, entry)

    assert api_id == "ha_assist_skills_weather"
    assert entry.data[CONF_API_ID] == "ha_assist_skills_weather"


def test_an_existing_id_is_left_alone():
    """Renaming a bundle must not move the id an assistant already selected."""
    hass = StubHass()
    entry = FakeEntry(title="Weather", data={CONF_API_ID: "ha_assist_skills_weather"})
    entry.title = "Weather and forecasts"

    api_id = _ensure_api_id(hass, entry)

    assert api_id == "ha_assist_skills_weather"
    assert hass.config_entries.entry_updates == []


def test_two_entries_with_the_same_title_get_different_ids():
    """Bundles are entries, so two people can name theirs "Weather". The second
    collides on the id, not on the label an assistant is shown."""
    first = FakeEntry(title="Weather", data={CONF_API_ID: "ha_assist_skills_weather"})
    first.entry_id = "aaaa1111"
    first.domain = DOMAIN
    second = FakeEntry(title="Weather")
    second.entry_id = "bbbb2222"
    second.domain = DOMAIN
    hass = StubHass([first, second])

    api_id = _ensure_api_id(hass, second)

    assert api_id == "ha_assist_skills_weather_bbbb2222"
    assert first.data[CONF_API_ID] == "ha_assist_skills_weather"


# --- flattening an older entry -----------------------------------------------


def test_a_retired_set_of_stored_skills_becomes_rows():
    hass = StubHass()
    entry = FakeEntry(
        {
            "s1": legacy_set_row(
                "s1",
                legacy_skills=[
                    skill_dict("Weather Today", body="Read today."),
                    skill_dict("Tomorrow", body="Read tomorrow."),
                ],
            )
        }
    )

    asyncio.run(_migrate_entry_shape(hass, entry))

    rows = [s for s in hass.config_entries.added if s.subentry_type == SUBENTRY_TYPE_SKILL]
    assert [s.title for s in rows] == ["Weather Today", "Tomorrow"]
    # A row carries the procedure's parts only: no name, no set.
    assert all(set(s.data) <= {"slug", "description", "body"} for s in rows)
    assert all(s.data["slug"] for s in rows)
    assert hass.config_entries.removed == ["s1"]


def test_a_retired_set_with_a_broken_skill_is_left_alone():
    hass = StubHass()
    entry = FakeEntry(
        {
            "s1": legacy_set_row(
                "s1",
                legacy_skills=[skill_dict("Good", body="do it"), {"name": "", "body": ""}],
            )
        }
    )

    asyncio.run(_migrate_entry_shape(hass, entry))

    assert hass.config_entries.added == []
    assert hass.config_entries.removed == []
    # Nothing moved, so nothing is stored twice: the list waits for a human.
    assert len(entry.subentries["s1"].data[CONF_SKILLS]) == 2


def test_flattening_twice_does_not_duplicate_rows():
    """The move is retry-safe: a second pass finds the rows already exist."""
    hass = StubHass()
    entry = FakeEntry(
        {"s1": legacy_set_row("s1", legacy_skills=[skill_dict("Weather Today", body="today.")])}
    )

    asyncio.run(_migrate_entry_shape(hass, entry))
    first = len(hass.config_entries.added)
    asyncio.run(_migrate_entry_shape(hass, entry))

    assert first == 1
    assert len(hass.config_entries.added) == 1


def test_a_skill_row_from_the_grouped_shape_is_cleaned_of_its_fields():
    hass = StubHass()
    entry = FakeEntry(
        {
            "k1": legacy_skill_pointing_at_a_set(
                "k1", "s1", "Weather Today", slug="weather-today"
            ),
            "s1": legacy_set_row("s1", title="Weather"),
        }
    )

    asyncio.run(_migrate_entry_shape(hass, entry))

    cleaned = entry.subentries["k1"].data
    assert CONF_SET not in cleaned
    assert "name" not in cleaned
    assert cleaned["slug"] == "weather-today"
    assert hass.config_entries.removed == ["s1"]


def test_a_current_entry_is_touched_by_nothing():
    hass = StubHass()
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today")}, data={CONF_API_ID: "x"})

    asyncio.run(_migrate_entry_shape(hass, entry))

    assert hass.config_entries.added == []
    assert hass.config_entries.removed == []
    assert hass.config_entries.updated == []
    assert hass.config_entries.entry_updates == []


def test_housekeeping_survives_a_row_that_cannot_be_removed():
    """A storage refusal is logged, not raised: one row must not fail the setup."""

    class Refusing(RecordingConfigEntries):
        def async_remove_subentry(self, entry, subentry_id) -> bool:
            raise ValueError("storage said no")

    hass = StubHass()
    hass.config_entries = Refusing()
    entry = FakeEntry({"s1": legacy_set_row("s1")})

    asyncio.run(_migrate_entry_shape(hass, entry))  # does not raise

    assert set(entry.subentries) == {"s1"}


def test_a_row_created_from_stored_data_is_a_mapping():
    """ConfigSubentry wants mapping data; a dict of the stored fields is what it
    gets, with no reference into the old list."""
    hass = StubHass()
    entry = FakeEntry({"s1": legacy_set_row("s1", legacy_skills=[skill_dict("One", body="b")])})

    asyncio.run(_migrate_entry_shape(hass, entry))

    data = hass.config_entries.added[0].data
    assert isinstance(data, MappingProxyType)
    assert data["slug"] == "one"
