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

import pytest
from conftest import FakeEntry, make_skill

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.data_entry_flow import section

from ha_assist_skills import config_flow as flow_module

from ha_assist_skills.config_flow import AssistSkillsConfigFlow, SkillSubentryFlow
from ha_assist_skills.model import validate_grants
from ha_assist_skills.const import (
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SET,
    CONF_ACTIONS,
    CONF_SLUG,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_NAME,
    MAX_TOOL_NOTE,
    SUBENTRY_TYPE_SKILL,
)


class StubConfigEntries:
    """The lookups a flow makes, plus the updates it asks for."""

    def __init__(self, entry: FakeEntry) -> None:
        self._entry = entry
        self.updated: list[tuple[str, dict, str | None]] = []

    def async_get_known_entry(self, entry_id: str) -> FakeEntry:
        return self._entry

    def async_entries(self, domain=None):
        return [self._entry]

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


def bundle_flow(entry: FakeEntry | None = None):
    flow = AssistSkillsConfigFlow()
    flow.context = {"source": SOURCE_USER}
    flow.hass = StubHass(entry or FakeEntry({}))
    return flow


def bundle(title: str) -> FakeEntry:
    return FakeEntry({}, title=title)


GOOD = {
    CONF_NAME: "Weather Today",
    CONF_DESCRIPTION: "Use when asked about today's weather.",
    CONF_BODY: "Read the weather entity.",
}


# --- naming a bundle ---------------------------------------------------------


def test_naming_a_bundle_creates_the_entry():
    result = asyncio.run(bundle_flow().async_step_user({"bundle_name": "Weather"}))
    assert result["type"] == "create_entry"
    assert result["title"] == "Weather"
    # The API id is written at setup, not here: the flow should not decide it.
    assert result["data"] == {}


def test_a_bundle_without_a_name_is_refused():
    for submitted in ({"bundle_name": ""}, {"bundle_name": "   "}, {"bundle_name": None}):
        result = asyncio.run(bundle_flow().async_step_user(submitted))
        assert result["type"] == "form"
        assert result["errors"] == {"base": "bundle_name_required"}


def test_a_bundle_name_over_the_cap_is_refused():
    result = asyncio.run(bundle_flow().async_step_user({"bundle_name": "x" * (MAX_SKILL_NAME + 1)}))
    assert result["errors"] == {"base": "bundle_name_too_long"}


# --- adding ------------------------------------------------------------------


def test_adding_a_skill_stores_the_row_the_reader_needs():
    """The exact contract the reader depends on: the derived slug and the two
    texts. This is the line that broke on the first live run."""
    result = add_skill(bundle("Weather"), skill=dict(GOOD))

    assert result["type"] == "create_entry"
    assert result["title"] == "Weather Today"  # the row shows the name
    assert result["data"][CONF_SLUG] == "weather-today"
    assert result["data"][CONF_DESCRIPTION] == GOOD[CONF_DESCRIPTION]
    assert result["data"][CONF_BODY] == GOOD[CONF_BODY]
    # The name lives in the row title; storing it again is how the two drift.
    assert CONF_NAME not in result["data"]
    # There is no group field left to fill in.
    assert CONF_SET not in result["data"]


def test_a_skill_can_be_added_to_an_empty_bundle():
    """The entry exists before any skill does, and the first one has nothing to
    conflict with."""
    result = add_skill(bundle("Kitchen"), skill=dict(GOOD))
    assert result["type"] == "create_entry"


def test_a_missing_field_is_named_by_that_field():
    """Each failure has its own message; a generic one would leave the human
    guessing which of the three boxes was wrong."""
    entry = bundle("Weather")
    for missing, reason in (
        (CONF_NAME, "name_required"),
        (CONF_DESCRIPTION, "description_required"),
        (CONF_BODY, "body_required"),
    ):
        user_input = {k: v for k, v in GOOD.items() if k != missing}
        result = asyncio.run(_refused_details(entry, user_input))
        assert result["type"] == "form", missing
        assert result["errors"] == {"base": reason}, missing
        assert result["description_placeholders"]["reasons"], missing


def test_a_description_over_the_cap_is_named_as_the_description():
    long_description = "x" * (MAX_SKILL_DESCRIPTION + 1)
    result = asyncio.run(_refused_details(bundle("Weather"), {**GOOD, CONF_DESCRIPTION: long_description}))
    assert result["errors"] == {"base": "description_too_long"}


def test_a_name_already_used_in_the_bundle_is_refused():
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", body="existing")})
    result = asyncio.run(_refused_details(entry, dict(GOOD)))
    assert result["errors"] == {"base": "skill_name_taken"}


def test_a_name_that_would_become_another_skill_identifier_is_refused():
    """Uniqueness is on the identifier the assistant reads, not the spelling."""
    entry = FakeEntry({"k1": make_skill("k1", "weather today", body="existing")})
    result = asyncio.run(_refused_details(entry, dict(GOOD)))
    assert result["errors"] == {"base": "skill_name_taken"}


# --- editing ----------------------------------------------------------------


def test_editing_a_skill_rewrites_the_row_and_keeps_its_identity():
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", body="old")})
    result = edit_skill(
        entry,
        "k1",
        skill={**GOOD, CONF_NAME: "Weather Tomorrow", CONF_BODY: "Read tomorrow."},
    )

    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    row = entry.subentries["k1"]
    assert row.title == "Weather Tomorrow"
    assert row.data[CONF_SLUG] == "weather-tomorrow"  # the identifier follows the name
    assert row.data[CONF_BODY] == "Read tomorrow."


def test_editing_a_skill_does_not_take_its_own_slug_as_a_conflict():
    """Saving an unchanged row must not refuse because the row itself holds that
    slug, and renaming to the same name is a no-op on the identifier."""
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", body="old")})
    result = edit_skill(entry, "k1", skill=dict(GOOD))
    assert result["type"] == "abort"


def test_an_edit_opens_on_the_whole_skill(registry):
    """One form, opened on everything the row holds: either half could be the
    one the author came to change."""
    entry = FakeEntry(
        {
            "k1": make_skill(
                "k1",
                "Weather Today",
                description="d",
                body="old procedure",
                actions=["weather.get_forecasts"],
            )
        }
    )
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")

    shown = asyncio.run(flow.async_step_reconfigure(None))
    # The merged form names which skill is being edited. The tool-name list
    # under the procedure was removed as redundant — the box and the namer
    # show the names — so the form must not carry one.
    assert shown["description_placeholders"]["slug"] == "weather-today"
    assert "names" not in shown["description_placeholders"]
    # Core sets a prefill as `suggested_value` in the marker's description
    # (data_entry_flow.add_suggested_values_to_schema), not as a default.
    assert prefill_of(shown) == {
        "name": "Weather Today",
        "description": "d",
        "body": "old procedure",
        "capabilities.actions": [{"action": "weather.get_forecasts"}],
    }


def test_an_edit_with_a_bad_value_leaves_the_row_as_it_was(registry):
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", body="old")})
    result = edit_skill(entry, "k1", skill={**GOOD, CONF_BODY: "   "})

    assert result["type"] == "form"
    assert result["errors"] == {"base": "body_required"}
    assert entry.subentries["k1"].data[CONF_BODY] == "old"


# --- a skill declaring a capability -------------------------------------------
#
# The grants box. A grant is picked from Home Assistant's own picker and nothing
# about it is typed — so what these checks cover is that the action is stored
# with whatever was filled in while picking it (that being what the picker shows
# again on an edit, and what the tool is called with), that the registry's
# silence about an action stops it being stored, and that an edit starts from what
# the row already grants.
#
# The registry lookup is stubbed to one carrying the two actions these checks use;
# the real one needs a whole Home Assistant. Everything else — reading the shape
# the picker returns, refusing a duplicate, storing the list — is the code here.

KNOWN = {"weather": {"get_forecasts": {}}, "light": {"turn_on": {}}}


@pytest.fixture
def registry(monkeypatch):
    async def descriptions(hass):
        return KNOWN

    monkeypatch.setattr(flow_module.service, "async_get_all_descriptions", descriptions)


# What an `ActionSelector` hands back: the action, plus whatever was filled in
# while picking it. What was filled in is kept and pinned (see model.Grant);
# `response_variable` is script plumbing, not part of a capability.
PICKED = [
    {
        "action": "weather.get_forecasts",
        "data": {"type": "twice_daily"},
        "target": {"entity_id": "weather.khky"},
        "response_variable": "forecast",
    }
]


async def _add(entry: FakeEntry, skill: dict, capabilities: dict):
    """Walk the dialog as it runs: one screen, one submit."""
    flow = skill_flow(entry)
    submitted = dict(skill)
    submitted["capabilities"] = capabilities
    return await flow.async_step_user(submitted)


def add_skill(entry: FakeEntry, *, skill: dict = GOOD, grants: object = None):
    return asyncio.run(_add(entry, skill, {"actions": grants or []}))


async def _edit(entry: FakeEntry, subentry_id: str, skill: dict, capabilities: dict):
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id=subentry_id)
    submitted = dict(skill)
    submitted["capabilities"] = capabilities
    return await flow.async_step_reconfigure(submitted)


def edit_skill(entry: FakeEntry, subentry_id: str, *, skill: dict = GOOD, grants: object = None):
    return asyncio.run(_edit(entry, subentry_id, skill, {"actions": grants or []}))


async def _refused_details(entry: FakeEntry, skill: dict):
    """One submit with an empty box: what comes back is the refusal from the
    field the author got wrong."""
    return await skill_flow(entry).async_step_user({**skill, "capabilities": {"actions": []}})


def prefill_of(result) -> dict:
    """What the dialog would put in the boxes: core stores a prefill as
    `suggested_value` on the field's description. Fields inside a section are
    keyed by their path, `capabilities.actions`."""
    flat: dict[str, object] = {}
    for key, val in result["data_schema"].schema.items():
        if isinstance(val, section):
            for inner in val.schema.schema:
                flat[f"{key}.{inner}"] = (inner.description or {}).get("suggested_value")
        else:
            flat[str(key)] = (key.description or {}).get("suggested_value")
    return flat


def test_the_form_renders_the_writing_with_a_collapsed_box(registry):
    """A new skill opens on the procedure, with the grants behind a closed box
    and nothing prefilled."""
    result = asyncio.run(skill_flow(FakeEntry({})).async_step_user(None))
    assert result["type"] == "form"
    assert result["step_id"] == "user"
    assert set(prefill_of(result).values()) == {None}


def field_keys(result) -> list:
    """The schema's field names in order — the same list the dialog lays out."""
    return [getattr(key, "schema", key) for key in result["data_schema"].schema]


def test_the_box_is_closed(registry):
    """The collapsed flag is what renders it as an expandable box; open by
    default it would be the first screen again."""
    result = asyncio.run(skill_flow(FakeEntry({})).async_step_user(None))
    box = next(
        val for val in result["data_schema"].schema.values() if isinstance(val, section)
    )
    assert box.options["collapsed"] is True


def box_of(result) -> section:
    return next(
        val for val in result["data_schema"].schema.values() if isinstance(val, section)
    )


def test_an_edit_of_a_row_with_tools_opens_the_box(registry):
    """A row that declares tools opens on them. The edit is about those rows;
    a closed box would hide the work the author opened the dialog for."""
    entry = FakeEntry(
        {"k1": make_skill("k1", "Weather Today", body="old", actions=["weather.get_forecasts"])}
    )
    shown = asyncio.run(
        skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1").async_step_reconfigure(None)
    )
    assert box_of(shown).options["collapsed"] is False


def test_an_edit_of_a_row_without_tools_keeps_the_box_closed(registry):
    """Empty stays empty: writing the procedure is the whole edit."""
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", body="old")})
    shown = asyncio.run(
        skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1").async_step_reconfigure(None)
    )
    assert box_of(shown).options["collapsed"] is True


def test_a_refused_grant_reopens_the_box_over_the_picks(registry):
    """A refused pick is the author mid-work in that box: the re-shown form
    carries their picks and must show them, not a closed heading."""
    result = add_skill(FakeEntry({}), grants=[{"action": "light.turn_on", "alias": "no spaces!"}])
    assert result["errors"] == {"base": "tool_name_invalid"}
    assert box_of(result).options["collapsed"] is False


def test_a_refused_skill_keeps_the_box_open_over_valid_grants(registry):
    """The grants passed their checks and are carried on the flow; a refusal
    about the procedure must not close the box over them."""
    result = add_skill(FakeEntry({}), skill={**GOOD, CONF_BODY: "   "}, grants=PICKED)
    assert result["errors"] == {"base": "body_required"}
    assert box_of(result).options["collapsed"] is False


def test_the_form_carries_no_tool_name_list(registry):
    """The list of defined tool names under the procedure was removed as
    redundant: the grant box shows the rows and the namer stamps their names.
    The form must stop offering the placeholder entirely."""
    result = asyncio.run(skill_flow(FakeEntry({})).async_step_user(None))
    assert "names" not in result["description_placeholders"]


def test_a_refused_submit_still_reports_the_reason(registry):
    """A refused submit re-renders the form with the reason the model-facing
    text gives; the removed tool-name list must not come back with it."""
    result = asyncio.run(
        skill_flow(FakeEntry({})).async_step_user(
            {**GOOD, CONF_BODY: "   ", "capabilities": {"actions": PICKED}}
        )
    )
    assert result["errors"] == {"base": "body_required"}
    assert "names" not in result["description_placeholders"]


def test_a_picked_action_is_stored_with_what_was_filled_in(registry):
    """The action's own description, fields and limits are read from the registry
    when the assistant is asked, so nothing of those is stored. What the author
    filled in is: it is their decision, and it is what the editor shows again."""
    result = add_skill(FakeEntry({}), grants=PICKED)

    assert result["type"] == "create_entry"
    assert result["data"][CONF_ACTIONS] == [
        {
            "action": "weather.get_forecasts",
            "alias": "weather__get_forecasts",
            "data": {"type": "twice_daily"},
            "target": {"entity_id": "weather.khky"},
        }
    ]
    assert set(result["data"]) == {CONF_SLUG, CONF_DESCRIPTION, CONF_BODY, CONF_ACTIONS}


def test_a_grant_written_as_plain_ids_is_stored_in_the_editors_shape(registry):
    """Rows written before values were kept hold bare ids; an edit normalizes
    them into what the editor reads — and gives each its canonical name, the
    same one the fallback would produce."""
    result = add_skill(FakeEntry({}), grants=["light.turn_on", "weather.get_forecasts"])
    assert result["data"][CONF_ACTIONS] == [
        {"action": "light.turn_on", "alias": "light__turn_on"},
        {"action": "weather.get_forecasts", "alias": "weather__get_forecasts"},
    ]


def test_no_grant_stores_no_key(registry):
    """Most skills need nothing of their own; an empty pick is a normal finish,
    and a stored key with nothing in it would say something different."""
    result = add_skill(FakeEntry({}), grants=[])
    assert result["type"] == "create_entry"
    assert CONF_ACTIONS not in result["data"]


def test_an_action_the_registry_does_not_know_is_refused_at_save(registry):
    """The picker cannot hand back an unknown action, but a row months old can:
    an integration removed, an action renamed. Saving is where that is noticed."""
    result = add_skill(FakeEntry({}), grants=["weather.get_forcast"])

    assert result["errors"] == {"base": "action_unknown"}
    assert "weather.get_forcast" in result["description_placeholders"]["reasons"]


def test_a_value_that_is_not_an_action_is_refused(registry):
    """A row written by anything else, or a picker shape with no action in it."""
    result = add_skill(FakeEntry({}), grants=[{"data": {"type": "hourly"}}])
    assert result["errors"] == {"base": "action_invalid"}


def test_a_grant_that_is_not_text_is_refused(registry):
    result = add_skill(FakeEntry({}), grants=[7])
    assert result["errors"] == {"base": "action_invalid"}


def test_a_skill_grants_at_most_the_stated_number(registry):
    """Each grant is a tool in every prompt this bundle is enabled for, so the
    limit is enforced here rather than discovered in a conversation."""
    grants = [f"light.turn_on_{n}" for n in range(9)]
    for n in range(9):
        KNOWN["light"][f"turn_on_{n}"] = {}
    result = add_skill(FakeEntry({}), grants=grants)

    assert result["errors"] == {"base": "actions_too_many"}
    assert "8" in result["description_placeholders"]["reasons"]


def test_a_second_skill_redeclaring_a_tool_is_allowed(registry):
    """Same action, same parameters: sharing, not a collision. The row keeps its
    own copy — the capability must survive the deletion of either skill — and
    the assistant is offered the tool once all the same."""
    entry = FakeEntry(
        {"k1": make_skill("k1", "Morning Round", actions=["weather.get_forecasts"])}
    )
    result = add_skill(entry, grants=["weather.get_forecasts"])

    assert result["type"] == "create_entry"
    assert result["data"][CONF_ACTIONS] == [
        {"action": "weather.get_forecasts", "alias": "weather__get_forecasts"}
    ]


def test_a_second_skill_claiming_a_name_with_a_different_tool_is_refused(registry):
    """The same name with different fixed parameters is two tools under one
    name; the message names who owns the name, so the author can either rename
    or match the existing declaration."""
    entry = FakeEntry(
        {
            "k1": make_skill(
                "k1",
                "Morning Round",
                actions=[{"action": "weather.get_forecasts", "data": {"type": "hourly"}}],
            )
        }
    )
    result = add_skill(entry, grants=["weather.get_forecasts"])

    assert result["errors"] == {"base": "tool_name_taken"}
    assert result["description_placeholders"]["granted_by"] == "Morning Round"


def test_a_rename_must_be_a_name_a_provider_accepts(registry):
    """Rename takes free text; only a name that survives the trip to the model
    is stored. Slugifying it here would break the procedure that names it."""
    for alias in ("Get me the weather!", "weather.get_forecasts", "x" * 65, ""):
        submitted = [{"action": "weather.get_forecasts", "alias": alias}]
        if alias:
            result = add_skill(FakeEntry({}), grants=submitted)
            assert result["errors"] == {"base": "tool_name_invalid"}, alias
    # An empty rename is no rename: the canonical name is stored, which is what
    # the row would have been offered under anyway — now written down.
    result = add_skill(
        FakeEntry({}), grants=[{"action": "weather.get_forecasts", "alias": "  "}]
    )
    assert result["type"] == "create_entry"
    assert result["data"][CONF_ACTIONS] == [
        {"action": "weather.get_forecasts", "alias": "weather__get_forecasts"}
    ]


def test_two_rows_of_one_bundle_cannot_share_a_tool_name(registry):
    """A chosen name may not take one another row already offers, whether that
    row chose it or derived it: the procedure could not say which tool it means."""
    entry = FakeEntry(
        {
            "k1": make_skill(
                "k1",
                "Morning Round",
                actions=[{"action": "weather.get_forecasts", "alias": "get_weather"}],
            )
        }
    )
    result = add_skill(entry, grants=[{"action": "light.turn_on", "alias": "get_weather"}])
    assert result["errors"] == {"base": "tool_name_taken"}

    entry = FakeEntry(
        {"k1": make_skill("k1", "Morning Round", actions=["light.turn_on"])}
    )
    result = add_skill(
        entry, grants=[{"action": "weather.get_forecasts", "alias": "light__turn_on"}]
    )
    assert result["errors"] == {"base": "tool_name_taken"}


def test_a_note_over_the_limit_is_refused_on_the_form(registry):
    result = add_skill(
        FakeEntry({}),
        grants=[{"action": "weather.get_forecasts", "note": "n" * (MAX_TOOL_NOTE + 1)}],
    )
    assert result["errors"] == {"base": "tool_note_too_long"}


def test_a_mixed_case_rename_saves_lowercase(registry):
    """One normalisation point: the stored row, the offered name, and the
    collision check all see the same lowercase text — a hand-written name and
    its lowercase twin are the same name."""
    result = add_skill(
        FakeEntry({}),
        grants=[{"action": "weather.get_forecasts", "alias": "MyTool"}],
    )
    assert result["type"] == "create_entry"
    assert result["data"][CONF_ACTIONS] == [
        {"action": "weather.get_forecasts", "alias": "mytool"}
    ]

    entry = FakeEntry(
        {
            "k1": make_skill(
                "k1",
                "Weather Today",
                actions=[{"action": "weather.get_forecasts", "alias": "mytool"}],
            )
        }
    )
    result = add_skill(entry, grants=[{"action": "light.turn_on", "alias": "MyTool"}])
    assert result["errors"] == {"base": "tool_name_taken"}


def test_saving_a_renamed_row_stores_the_name_and_note_with_the_action(registry):
    result = add_skill(
        FakeEntry({}),
        grants=[
            {
                "action": "weather.get_forecasts",
                "alias": "get_weather_now",
                "note": "say it before advising on rain",
            }
        ],
    )
    assert result["type"] == "create_entry"
    assert result["data"][CONF_ACTIONS] == [
        {
            "action": "weather.get_forecasts",
            "alias": "get_weather_now",
            "note": "say it before advising on rain",
        }
    ]


def test_a_renamed_row_opens_with_its_name(registry):
    """The row is edited as it was written: its Rename prefills the block with
    the offered name, not the name the action would derive."""
    entry = FakeEntry(
        {
            "k1": make_skill(
                "k1",
                "Weather Today",
                actions=[{"action": "weather.get_forecasts", "alias": "get_weather_now"}],
            )
        }
    )
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
    result = asyncio.run(flow.async_step_reconfigure(None))

    assert prefill_of(result)["capabilities.actions"] == [
        {"action": "weather.get_forecasts", "alias": "get_weather_now"}
    ]



def test_editing_a_row_is_not_a_collision_with_itself(registry):
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", actions=["weather.get_forecasts"])})
    result = edit_skill(entry, "k1", grants=["weather.get_forecasts"])

    assert result["type"] == "abort"
    assert entry.subentries["k1"].data[CONF_ACTIONS] == [
        {"action": "weather.get_forecasts", "alias": "weather__get_forecasts"}
    ]


def test_an_edit_starts_from_the_stored_grants(registry):
    """The picker is handed its own shape, not our ids.

    `ha-selector-action` renders a sequence of script actions (each naming the
    action with an `action` key), so a bare string opens it on an empty list: the
    row would still hold its grants while the dialog showed none — and an edit
    that submitted what it showed would take them away.
    """
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", actions=["weather.get_forecasts"])})

    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
    assert prefill_of(asyncio.run(flow.async_step_reconfigure(None)))[
        "capabilities.actions"
    ] == [{"action": "weather.get_forecasts"}]


def test_an_edit_shows_the_target_that_was_chosen(registry):
    """A target is the author's choice, so re-opening the skill must show it.

    This is what the dialog got wrong the first time: the id came back and the
    target did not, so the block looked empty and the next save would have taken
    the choice away.
    """
    entry = FakeEntry(
        {
            "k1": make_skill(
                "k1",
                "Weather Today",
                actions=[
                    {
                        "action": "weather.get_forecasts",
                        "data": {"type": "twice_daily"},
                        "target": {"entity_id": "weather.khky"},
                    }
                ],
            )
        }
    )

    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
    assert prefill_of(asyncio.run(flow.async_step_reconfigure(None)))[
        "capabilities.actions"
    ] == [
        {
            "action": "weather.get_forecasts",
            "data": {"type": "twice_daily"},
            "target": {"entity_id": "weather.khky"},
        }
    ]


def test_the_picker_shape_survives_the_round_trip(registry):
    """What the dialog prefills is what the picker submits, and what we store."""
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", actions=["weather.get_forecasts"])})

    async def run():
        flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
        shown = prefill_of(await flow.async_step_reconfigure(None))["capabilities.actions"]
        assert [g.action for g in validate_grants(shown, {})[0]] == ["weather.get_forecasts"]
        # The editor adds a second action to what it was shown, fields and all.
        picked = [
            {"action": "weather.get_forecasts"},
            {"action": "light.turn_on", "data": {"brightness": 40}},
        ]
        return await flow.async_step_reconfigure(
            {**GOOD, "capabilities": {"actions": picked}}
        )

    result = asyncio.run(run())
    assert result["type"] == "abort"
    assert entry.subentries["k1"].data[CONF_ACTIONS] == [
        {"action": "weather.get_forecasts", "alias": "weather__get_forecasts"},
        {
            "action": "light.turn_on",
            "alias": "light__turn_on",
            "data": {"brightness": 40},
        },
    ]


def test_an_edit_that_removes_every_grant_takes_the_stored_list_with_it(registry):
    """`data_updates` can only add keys, so an edit replaces the row's data."""
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", actions=["weather.get_forecasts"])})
    result = edit_skill(entry, "k1", grants=[])

    assert result["type"] == "abort"
    assert CONF_ACTIONS not in entry.subentries["k1"].data


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
