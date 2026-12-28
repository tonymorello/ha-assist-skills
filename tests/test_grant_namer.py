"""The frontend grant namer ships with the integration and mirrors the naming rule.

The stamp in the browser is a courtesy; `model.tool_name` is the authority.
These tests cannot run the JS, so they pin the two facts that matter: the file
is served, and its derivation is the same expression as the backend's — a
silent drift between them would show rows named one way and tools offered
another.
"""

import re
from pathlib import Path

from custom_components.ha_assist_skills import DOMAIN, model

WEB_DIR = Path(__file__).parent.parent / "custom_components" / "ha_assist_skills" / "web"


def js() -> str:
    return (WEB_DIR / "grant_namer.js").read_text()


def test_the_namer_is_shipped_in_the_package():
    assert (WEB_DIR / "grant_namer.js").is_file()


def test_the_namer_derives_the_same_name_the_backend_does():
    source = js()
    # model.tool_name replaces every dot with a double underscore; the JS must
    # say the same thing, not a single-dot variant.
    assert 'replaceAll(".", "__")' in source
    assert 'model.tool_name' in source  # the comment that points at the authority
    assert model.tool_name("recorder.get_history") == "recorder__get_history"


def test_the_namer_only_acts_inside_this_integration():
    source = js()
    assert f'const DOMAIN = "{DOMAIN}"' in source
    assert 'el.tagName === "STEP-FLOW-FORM"' in source
    assert 'el.tagName === "HA-AUTOMATION-ACTION-ROW"' in source
    # The gate matches our own serialized schema fingerprint, NOT domain or
    # handler: in a subentry flow both arrive as [entry_id, subentry_type] —
    # observed live on vm106, which is why every earlier gate silently failed.
    # The match is on the serialized JSON text: the exact structure of
    # data_schema is a serialization detail, and a structural destructure
    # threw live (vm106) — the listener must not crash on a core shape it
    # does not recognize.
    assert "form.step && form.step.data_schema" in source
    assert 'JSON.stringify(schema)' in source
    assert "'\"capabilities\"'" in source
    assert "'\"actions\"'" in source
    assert "'\"action\"'" in source
    assert "catch" in source


def test_the_namer_listens_in_capture_and_stamps_the_original_event():
    """The parent row handler calls `stopPropagation` (sortable-list mixin,
    itemChanged), so a bubble-phase window listener never sees these events —
    observed live on vm106, 2026-12-22. Capture sees every composed event
    before any inner handler. Re-dispatching a stamped second event did not
    land either; what works is writing the alias into the original event's
    value while it is still on its way down, so core's own update path
    carries it."""
    source = js()
    assert "{ capture: true }" in source
    assert "value.alias = name" in source
    assert "queueMicrotask" not in source
    # Only whole-row sources: the editor merges the previous block's alias,
    # so inner parameter events must not drive the tracking.
    assert 'path[0].tagName !== "HA-AUTOMATION-ACTION-EDITOR"' in source
    # The row shows the lowercase text the save will store.
    assert "toLowerCase()" in source


def test_the_namer_lowercases_the_header_display_only_in_our_flow():
    """Core paints the row header with `capitalizeFirstLetter` over the stored
    alias. The fix is parent-side (Tony's): `text-transform` is inherited and
    inheritance crosses shadow boundaries, so rules planted in the dialog's
    shadow roots reach the rows without their cooperation. A wrapped
    connectedCallback was tried first and never ran (the wrap was on the live
    class — verified via console snippet on vm106); the design must not depend
    on the row lifecycle."""
    source = js()
    assert "text-transform: lowercase" in source
    assert "ha-automation-action-row { text-transform: lowercase; }" in source
    assert 'h3[slot="header"] { text-transform: lowercase; }' in source
    # NOT ::slotted([slot="header"]): ha-form-expandable slots a DIV with
    # slot="header" for section titles, and a broad slotted rule lowercased
    # "Grant tool usage" too (observed live, vm106). Rows use h3 — the h3
    # selector alone discriminates.
    assert "::slotted" not in source
    assert "data-gsn-style" in source
    # Section descriptions are plain text (lit interpolation, not markdown),
    # so the \n\n paragraph breaks need white-space: pre-wrap to render.
    assert "p { white-space: pre-wrap; }" in source
    # The "No Target Set" chip is core's error state for an action that takes
    # a target but has none (ha-automation-row-targets.ts::_renderTargetBadge
    # renders a .target element with .error when the target is empty and
    # required). A skill grant with an open target is the design, so the chip
    # is a false alarm here. The rule MUST be a bare selector: descendant
    # combinators do not cross shadow boundaries, so a host-anchored
    # selector matched nothing (verified live on vm106, 2026-12-28) — unlike
    # the text-transform rules, `display` does not inherit and has to apply
    # to the element inside its own shadow. Scoping is the schema gate on the
    # dialog, not the selector. Checked against the quoted rule strings the
    # style joins into — the comments may quote the dead selector, the
    # emitted rules must not.
    style_block = source.split("const GSN_STYLE = [")[1].split("].join")[0]
    rules = re.findall(r'"([^"]+)"', style_block)
    assert ".target.error { display: none; }" in rules
    assert not any("ha-automation-row-targets" in r for r in rules)
    # The trailing "Response variable" row is script plumbing this integration
    # never reads (Grant.as_config drops it) and ActionSelectorConfig has no
    # knob to hide it. It is the sibling <ha-settings-row> after
    # <ha-service-control> in ha-automation-action-service's shadow — the
    # sibling rule can only match there, because a host is never inside its
    # own shadow, so the service control's own rows stay untouched.
    assert "ha-service-control + ha-settings-row { display: none; }" in rules
    assert "MutationObserver" in source
    # Planting alone is not enough when a row re-renders later: removing a
    # target re-creates the target row's shadow root, which painted the chip
    # unstyled until the next poll tick (flash, observed live vm106
    # 2026-12-28). Every planted root must also be watched for added
    # elements; Mutation callbacks are microtasks and run before the paint,
    # so the rules land in a fresh shadow root before its chip is visible.
    # The poll stays as the backstop, not the mechanism. And the watcher must
    # terminate: our own plant is a mutation inside the watched root, so if
    # plantStyle accepted the added <style> node as a root it would nest a
    # style inside a style, each triggering another callback — observed live
    # as a frozen frontend (vm106, 2026-12-28). Only ShadowRoots are planted
    # into and watched, so the follow-up record the plant itself produces is
    # a no-op.
    assert "observedRoots = new WeakSet()" in source
    assert ".observe(r, { childList: true, subtree: true })" in source
    assert "rec.addedNodes" in source
    assert "watchRoot(r)" in source
    assert "!(r instanceof ShadowRoot)" in source
    # Tony's fix for the remaining flash (`1d0a0c8`, verified live on vm106):
    # the style element must be PREPENDED into the root, never appended.
    # Reason (Tony's): the component's own CSS precedes the dynamic elements,
    # so an added chip renders from a style already complete; an appended
    # sheet wins only on the next pass, re-rendering an already-painted
    # element — the flash. The style is ready on the first pass only if it
    # precedes the elements. Do not "tidy" prepend back to appendChild.
    assert "root.prepend(style)" in source
    assert "r.prepend(style)" in source
    assert "appendChild(style)" not in source
    assert 'node.tagName === "DIALOG-DATA-ENTRY-FLOW"' in source
    # The flow host is persistent inside <home-assistant> (observed live:
    # path body/home-assistant/dialog-data-entry-flow; opening a dialog
    # mutates nothing any observer sees — neither the body observer nor the
    # row's connect callback ever fired), so a slow targeted poll of the
    # host is the real trigger — and it must scan EVERY host, since a stale
    # empty one must not shadow the live dialog.
    assert 'r.querySelectorAll("dialog-data-entry-flow")' in source
    assert "forEachShadow(document.body" in source
    assert "setInterval(pollFlow, 1000)" in source
    # Proven path kept: gated row events decorate the row's own shadow too.
    assert "lowerHeader(row)" in source
    # Scoped: the attempt chain runs only when our schema fingerprint hits.
    assert "ourSchema(form.step && form.step.data_schema)" in source
    # The dead row-lifecycle hook must not come back.
    assert "connectedCallback" not in source


def test_the_setup_registers_the_file_and_the_extra_url():
    source = (WEB_DIR.parent / "__init__.py").read_text()
    assert "async_register_static_paths" in source
    assert "add_extra_js_url" in source
    assert "grant_namer.js" in source
