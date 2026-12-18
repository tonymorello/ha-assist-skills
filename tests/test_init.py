"""The housekeeping that runs beside the registry: migration and orphan rows.

These are the paths that touch real storage, so they are exercised against a
config-entry stand-in that records what was asked for. A real Home Assistant is
not needed: the helpers call the sync config-entry callbacks only.
"""

from __future__ import annotations

import asyncio
from types import MappingProxyType

from conftest import FakeEntry, make_set, make_skill, skill_dict

from ha_assist_skills import _drop_orphan_skills, _migrate_legacy_skills
from ha_assist_skills.const import CONF_SET, CONF_SKILLS, SUBENTRY_TYPE_SKILL


class RecordingConfigEntries:
    """The three config-entry callbacks the housekeeping uses, recorded."""

    def __init__(self) -> None:
        self.added: list = []
        self.removed: list[str] = []
        self.updated: list = []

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


class StubHass:
    def __init__(self) -> None:
        self.config_entries = RecordingConfigEntries()


def test_stored_skills_become_rows_and_the_old_field_is_cleared():
    hass = StubHass()
    entry = FakeEntry(
        {
            "s1": make_set(
                "s1",
                title="Weather",
                legacy_skills=[
                    skill_dict("Weather Today", body="Read today."),
                    skill_dict("Tomorrow", body="Read tomorrow."),
                ],
            )
        }
    )

    asyncio.run(_migrate_legacy_skills(hass, entry))

    rows = [s for s in hass.config_entries.added if s.subentry_type == SUBENTRY_TYPE_SKILL]
    assert [s.title for s in rows] == ["Weather Today", "Tomorrow"]
    assert all(s.data[CONF_SET] == "s1" for s in rows)
    assert all(s.data["slug"] for s in rows)
    # Rows were added to the entry and the set's data no longer carries them.
    assert "s1" in [call[0] for call in hass.config_entries.updated]
    assert CONF_SKILLS not in entry.subentries["s1"].data


def test_a_set_with_a_broken_stored_skill_is_left_alone():
    hass = StubHass()
    entry = FakeEntry(
        {
            "s1": make_set(
                "s1",
                legacy_skills=[skill_dict("Good", body="do it"), {"name": "", "body": ""}],
            )
        }
    )

    asyncio.run(_migrate_legacy_skills(hass, entry))

    assert hass.config_entries.added == []
    assert hass.config_entries.updated == []
    # Nothing moved, so nothing is stored twice: the list waits for a human.
    assert len(entry.subentries["s1"].data[CONF_SKILLS]) == 2


def test_migrating_twice_does_not_duplicate_rows():
    """The move is retry-safe: a second pass finds the rows already exist."""
    hass = StubHass()
    entry = FakeEntry(
        {"s1": make_set("s1", legacy_skills=[skill_dict("Weather Today", body="today.")])}
    )

    asyncio.run(_migrate_legacy_skills(hass, entry))
    first = len(hass.config_entries.added)
    asyncio.run(_migrate_legacy_skills(hass, entry))

    assert first == 1
    assert len(hass.config_entries.added) == 1


def test_rows_whose_set_was_deleted_are_removed():
    """Deleting a set deletes only the set, so every row that pointed at it is
    left reading nothing. They go with it."""
    hass = StubHass()
    entry = FakeEntry(
        {
            "s1": make_set("s1", title="Weather"),
            "k1": make_skill("k1", "s1", "Kept", body="b"),
            "k2": make_skill("k2", "gone", "Already homeless", body="b"),
        }
    )
    # The set is gone from the entry — deleting a set deletes only the set.
    entry.subentries.pop("s1")

    asyncio.run(_drop_orphan_skills(hass, entry))

    assert sorted(hass.config_entries.removed) == ["k1", "k2"]
    assert entry.subentries == {}


def test_housekeeping_survives_a_row_that_cannot_be_removed():
    """A storage refusal is logged, not raised: one row must not fail the setup."""

    class Refusing(RecordingConfigEntries):
        def async_remove_subentry(self, entry, subentry_id) -> bool:
            raise ValueError("storage said no")

    hass = StubHass()
    hass.config_entries = Refusing()
    entry = FakeEntry({"k2": make_skill("k2", "gone", "Orphan", body="b")})

    asyncio.run(_drop_orphan_skills(hass, entry))  # does not raise

    assert set(entry.subentries) == {"k2"}


def test_a_row_created_from_stored_data_is_a_plain_mapping():
    """ConfigSubentry wants mapping data; a dict of the stored fields is what it
    gets, with no reference into the old list."""
    hass = StubHass()
    entry = FakeEntry({"s1": make_set("s1", legacy_skills=[skill_dict("One", body="b")])})

    asyncio.run(_migrate_legacy_skills(hass, entry))

    data = hass.config_entries.added[0].data
    assert isinstance(data, MappingProxyType)
    assert data[CONF_SET] == "s1"
