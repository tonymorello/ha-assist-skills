"""The skill set page shim ships with the integration and stays in its lane.

It renames core's "Add entry" button and answers a "Move to another skill
set" menu item — both decorations core offers no hook for. These tests cannot
run the JS, so they pin what matters: the file is shipped, it scopes itself by
the page element's own `domain`, and the move is one call to the backend
service — the shim holds no authority over what a move means.
"""

from pathlib import Path

from custom_components.ha_assist_skills import DOMAIN

WEB_DIR = Path(__file__).parent.parent / "custom_components" / "ha_assist_skills" / "web"


def js() -> str:
    return (WEB_DIR / "skill_set_page.js").read_text()


def test_the_page_shim_is_shipped_in_the_package():
    assert (WEB_DIR / "skill_set_page.js").is_file()


def test_the_shim_loads_once():
    source = js()
    assert "if (window.haAssistSkillsSetPage)" in source


def test_the_shim_scopes_itself_to_this_integration():
    """The button swap happens only on the page whose own `domain` property is
    ours; the menu item only on rows whose own `entry.domain` is ours — other
    integrations have subentry rows too (memory banks, STT/TTS rows), and the
    rows render in a shadow nested inside the entry row, so the walk searches
    every shadow and the property scopes what it finds."""
    source = js()
    assert f'const DOMAIN = "{DOMAIN}"' in source
    assert 'page.domain !== DOMAIN' in source
    assert 'row.entry.domain !== DOMAIN' in source
    assert "ha-config-integration-page" in source


def test_the_add_button_is_renamed_and_nothing_else_about_it():
    source = js()
    assert 'ADD_OLD = "Add entry"' in source
    assert 'ADD_NEW = "Add skill set"' in source
    # A text swap on the button's content: the button's own click handler —
    # which opens the config flow — is untouched, so the flow it starts is
    # still core's.
    assert "querySelectorAll(\"ha-button\")" in source


def test_the_move_item_is_inserted_into_the_core_menu_and_answered_our_value():
    """`ha-config-sub-entry-row.ts` (frontend 20261223.0) builds its menu from
    fixed items and its `_handleMenuAction` switches on the values it knows;
    an item with an unknown value is ignored by core and answered here."""
    source = js()
    assert 'ha-dropdown-item[value="rename"]' in source
    assert "insertBefore" in source
    assert 'addEventListener("wa-select"' in source
    assert "ev.detail.item" in source


def test_a_move_is_one_call_to_the_service_and_the_ids_are_the_rows_own():
    source = js()
    assert f'callService("{DOMAIN}"' not in source  # the constant is used, not spelled out
    assert "hass.callService(DOMAIN, \"move_skill\"" in source
    assert "entry_id: row.entry.entry_id" in source
    assert "subentry_id: sub.subentry_id" in source
    assert "target_entry_id: target.entry_id" in source


def test_the_picker_lists_sets_from_core_and_never_this_rows_own():
    """`hass.callWS({type: "config_entries/get", domain})` is the exact call
    core's `getConfigEntries` data helper makes at frontend 20261223.0 —
    invented APIs do not exist here (`connection.callMessage` threw live,
    2026-12-28)."""
    source = js()
    assert 'callWS({ type: "config_entries/get", domain: DOMAIN })' in source
    assert "e.entry_id !== row.entry.entry_id" in source


def test_the_overlay_lives_in_the_light_dom():
    """A dialog inside a shadow is stranded when lit re-renders that shadow;
    the overlay is appended to the document instead."""
    source = js()
    assert "document.body.appendChild(overlay)" in source
