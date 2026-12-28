/**
 * Assist Skills — grant namer.
 *
 * Stamps the canonical tool name onto an action row the moment its action is
 * chosen, so the row shows what the assistant will call it before the form is
 * saved. The backend repeats the same rule at save and is the authority:
 * `model.tool_name` derives `domain__name` from the action id, and names are
 * validated and checked for collisions there. If that rule ever changes, this
 * file must change with it — the stamp is a courtesy, the save is the truth.
 *
 * Mechanism: the integration serves this file via a static path and registers
 * it with `frontend.add_extra_js_url`, so the browser loads it on every page
 * (the same route custom panels take). It listens for Home Assistant's
 * `value-changed` events — fired composed, they cross shadow boundaries, and
 * must be observed in the CAPTURE phase because the parent row handler stops
 * propagation — and acts only inside this integration's own config dialogs:
 * the composed path must contain a `step-flow-form` whose step `data_schema`
 * is our skill form (a `capabilities` section carrying an `actions`
 * action-selector). Neither `domain` nor `handler` identifies the flow: in a
 * subentry flow both arrive as `[entry_id, subentry_type]`. That keeps
 * automations, scripts, and every other flow untouched.
 *
 * Behaviour:
 *  - A row whose action is a `domain.service` and has no alias receives
 *    `alias: domain__service` written into the original captured event: capture
 *    runs before the parent's handler reads `ev.detail.value`, so core's own
 *    update path carries the stamp into the row. Re-dispatching a second event
 *    from here does not land (observed live, vm106).
 *  - A name the author set by hand is never overwritten. A name this script
 *    stamped is updated if the row's action changes, and left alone otherwise.
 *  - Re-picking an action on a named row: the author's name survives; only a
 *    name equal to this script's own derivation of the previous action is
 *    replaced.
 *  - Display: core paints the row header with `capitalizeFirstLetter` over
 *    whatever the alias holds, so a stored lowercase name shows capitalized.
 *    Inside our own dialogs only, the script plants `text-transform:
 *    lowercase` rules in the dialog's shadow roots — parent-side, because
 *    the property inherits across shadow boundaries and needs no cooperation
 *    from the rows. Display-only; automations keep core's look.
 *  - Display: a target-taking action with no target shows a red
 *    "No Target Set" chip. In an automation that means the action will call
 *    nothing; in a skill grant an open target is the design — the assistant
 *    chooses it at call time — so the chip is a false alarm. Inside our own
 *    dialogs only, the script hides the chip's error state. The chip is a
 *    `.target` element carrying `.error` inside `ha-automation-row-targets`'s
 *    shadow (`ha-automation-row-targets.ts::_renderTargetBadge`, 2026.12);
 *    `display` does not inherit across shadow boundaries, so the rule is a
 *    bare selector riding the style element planted into every shadow root of
 *    our dialog — scoping comes from the schema gate, not the selector. The
 *    style element is PREPENDED into the root, not appended (Tony,
 *    `1d0a0c8`, verified live on vm106). Reason (Tony's): the component's own
 *    CSS sits in the shadow root BEFORE the dynamic elements, so the browser
 *    renders a freshly added chip from a style already complete; a sheet
 *    appended after that point wins on the next pass, forcing a full
 *    re-render of an element that had already been painted — the visible
 *    flash. Prepending puts our rules where the first pass finds them.
 *    Every planted root is also watched for added elements, so a row that
 *    re-renders later (removing a target re-creates the target row's shadow)
 *    is decorated before its first paint, not on the next poll tick.
 *  - Display: the action editor's trailing "Response variable" row is hidden.
 *    A grant stores no response variable (`Grant.as_config` drops it) and
 *    `ActionSelectorConfig` has no knob to hide the row, so the only lever
 *    is our planted style: a sibling rule for the `ha-settings-row` that
 *    follows `ha-service-control` inside the service element's shadow. It
 *    cannot match anywhere else — a host is never inside its own shadow.
 */
(() => {
  if (window.haAssistSkillsGrantNamer) {
    return;
  }
  window.haAssistSkillsGrantNamer = true;

  const DOMAIN = "ha_assist_skills";
  const ACTION_RE = /^[a-z0-9_]+\.[a-z0-9_]+$/;

  // Mirrors model.tool_name: every dot becomes a double underscore.
  const canonical = (action) => action.replaceAll(".", "__");

  // The action each row last carried, so a stamped name can be recognised and
  // replaced while an author's name is not.
  const known = new WeakMap();

  // The integration's own schema is the fingerprint: our skill form is the
  // only one carrying a `capabilities` section with an `actions`
  // action-selector. Match it in the serialized JSON — the exact shape of
  // `data_schema` is a serialization detail (a structural destructure threw
  // live, vm106), but these three tokens together are ours by construction
  // (_SKILL_SCHEMA). Neither `domain` nor `handler` works: in a subentry
  // flow both arrive as `[entry_id, subentry_type]`.
  const ourSchema = (schema) => {
    if (!schema) {
      return false;
    }
    try {
      const text = JSON.stringify(schema);
      return (
        text.includes('"capabilities"') &&
        text.includes('"actions"') &&
        text.includes('"action"')
      );
    } catch {
      return false;
    }
  };

  // Display: core paints the row header with capitalizeFirstLetter over the
  // stored alias. The fix is parent-side (Tony's suggestion): text-transform
  // is an inherited property, and inheritance crosses shadow boundaries, so a
  // rule planted in an ancestor shadow reaches the row header without waiting
  // for the row itself — and a wrapped row-connect hook is unnecessary (it
  // demonstrably installed on the live class, yet never ran: observed
  // via the console snippet, vm106). We watch the document for dialogs
  // attaching, and when one carries our schema fingerprint we plant the rules
  // in every shadow root inside it. The three selectors touch only action
  // rows and their headers — labels, prose and other dialogs are untouched.
  const GSN_STYLE = [
    "ha-automation-action-row { text-transform: lowercase; }",
    'h3[slot="header"] { text-transform: lowercase; }',
    // Section descriptions are interpolated as plain text by
    // ha-form-expandable (html`<p>${description}</p>`), so paragraph breaks
    // written as \n\n in strings.json collapse without this.
    "p { white-space: pre-wrap; }",
    // An open target is intentional here, so the chip's "no target" error
    // state is not one. The chip is a .target.error element inside
    // ha-automation-row-targets' shadow, and a descendant combinator CANNOT
    // cross a shadow boundary — `ha-automation-row-targets .target.error`
    // matched nothing (verified live, vm106; unlike text-transform, display
    // does not inherit). The bare selector is correct precisely because the
    // style is planted into every shadow root of OUR dialog: scoping comes
    // from the schema gate, not the selector. .target.error is only ever set
    // for an empty required target; missing targets use .warning, which stays.
    ".target.error { display: none; }",
    // The action editor's trailing "Response variable" row: rendered as a
    // sibling <ha-settings-row> right after <ha-service-control> inside
    // ha-automation-action-service's shadow (frontend
    // src/panels/config/automation/action/types/ha-automation-action-service.ts,
    // dev). It is inert for a grant — `Grant.as_config` drops
    // response_variable — and ActionSelectorConfig offers no knob to hide
    // it, so the rule is ours. The sibling combinator holds within one
    // shadow root, and no shadow root but the service element's can contain
    // a <ha-service-control> element (a host is never inside its own
    // shadow), so this matches exactly the row that trails the service
    // picker — target and data controls inside ha-service-control's own
    // shadow are untouched.
    "ha-service-control + ha-settings-row { display: none; }",
  ].join("\n");

  const forEachShadow = (root, fn) => {
    fn(root);
    for (const el of root.querySelectorAll("*")) {
      if (el.shadowRoot) {
        forEachShadow(el.shadowRoot, fn);
      }
    }
  };

  const findForm = (host) => {
    let hit = null;
    forEachShadow(host.shadowRoot ?? host, (r) => {
      hit = hit || r.querySelector("step-flow-form");
    });
    return hit;
  };

  // Per-row decoration: proven to work live (vm106), so gated row events
  // plant the rule directly in the row's own shadow, without waiting for
  // the poll's next tick.
  const lowerHeader = (row) => {
    const root = row.shadowRoot;
    if (!root || root.querySelector("[data-gsn-style]")) {
      return;
    }
    const style = document.createElement("style");
    style.setAttribute("data-gsn-style", "");
    style.textContent = GSN_STYLE;
    root.prepend(style);
  };

  // Only shadow roots carry our rules: a style element or a light-DOM host
  // needs none, and planting into them made our OWN plant a fresh mutation
  // inside a watched root — style into style, callback after callback, an
  // infinite cascade that froze the UI (observed live, vm106, 2026-12-28).
  const plantStyle = (r) => {
    if (!(r instanceof ShadowRoot) || r.querySelector("[data-gsn-style]")) {
      return false;
    }
    const style = document.createElement("style");
    style.setAttribute("data-gsn-style", "");
    style.textContent = GSN_STYLE;
    r.prepend(style);
    return true;
  };

  // Rows re-render after the dialog was decorated: removing a target
  // re-creates the target row's shadow root, so a planted style alone does
  // not reach the new chip. Mutation callbacks are microtasks that run before
  // the next paint, so watching every planted root for added elements lands
  // the rules in a freshly created shadow root before its chip is ever
  // visible. The poll stays as the backstop for roots that existed before we
  // ever looked.
  const observedRoots = new WeakSet();
  const watchRoot = (r) => {
    if (!(r instanceof ShadowRoot) || observedRoots.has(r)) {
      return;
    }
    observedRoots.add(r);
    new MutationObserver((records) => {
      for (const rec of records) {
        for (const node of rec.addedNodes) {
          if (node.nodeType === 1) {
            plantInShadows(node);
          }
        }
      }
    }).observe(r, { childList: true, subtree: true });
  };

  const plantInShadows = (host) => {
    let planted = 0;
    forEachShadow(host.shadowRoot ?? host, (r) => {
      if (plantStyle(r)) {
        planted++;
      }
      watchRoot(r);
    });
    return planted;
  };

  // The dialog and its form render asynchronously after the host attaches, so
  // retry briefly until the schema is present, then plant — and plant again a
  // few times while the box contents render. Bounded and cheap: one attempt
  // chain per dialog the observer ever sees.
  const seenDialogs = new WeakSet();
  const decorateDialog = (host) => {
    if (seenDialogs.has(host)) {
      return;
    }
    seenDialogs.add(host);
    let tries = 0;
    const attempt = () => {
      tries++;
      const form = findForm(host);
      if (form && ourSchema(form.step && form.step.data_schema)) {
        for (const delay of [300, 800, 1500]) {
          setTimeout(() => plantInShadows(host), delay);
        }
        return;
      }
      if (tries < 15) {
        setTimeout(attempt, 200);
      }
    };
    attempt();
  };

  new MutationObserver((records) => {
    for (const rec of records) {
      for (const node of rec.addedNodes) {
        if (
          node.nodeType === 1 &&
          (node.tagName === "DIALOG-DATA-ENTRY-FLOW" ||
            node.querySelector?.("dialog-data-entry-flow"))
        ) {
          decorateDialog(node);
        }
      }
    }
    // Kept for a dialog host that ever attaches fresh; in practice the host
    // is persistent — see below.
  }).observe(document.body, { childList: true, subtree: true });

  // The flow host is persistent: it sits inside <home-assistant> from page
  // load and is reused for every dialog — opening one changes no node
  // anywhere an observer sees (observed live on vm106: neither the subtree
  // observer nor the row's connect callback ever fired). So ask the hosts
  // directly on a slow tick: scan every dialog-data-entry-flow element (a
  // stale empty one must not shadow the live one), walk only their shadows,
  // plant idempotently.
  const pollFlow = () => {
    // Walk shadow trees: the host sits inside <home-assistant>'s shadow
    // root, so document.querySelectorAll (light DOM only) finds nothing
    // (observed live: the poll stayed silent while the console walk from
    // the same shadow roots saw the form — vm106).
    const hosts = [];
    forEachShadow(document.body, (r) => {
      hosts.push(...r.querySelectorAll("dialog-data-entry-flow"));
    });
    if (!hosts.length) {
      return;
    }
    for (const host of hosts) {
      const form = findForm(host);
      if (form && ourSchema(form.step && form.step.data_schema)) {
        plantInShadows(host);
      }
    }
  };
  pollFlow();
  setInterval(pollFlow, 1000);


  window.addEventListener(
    "value-changed",
    (ev) => {
      const path = ev.composedPath();
      const row = path.find((el) => el.tagName === "HA-AUTOMATION-ACTION-ROW");
      const form = path.find((el) => el.tagName === "STEP-FLOW-FORM");
      if (!row || !form || !ourSchema(form.step && form.step.data_schema)) {
        return;
      }
      lowerHeader(row);

      // Only events the row itself or its editor dispatch. Inner form-field
      // events (from the action's parameter UI) are also visible to capture —
      // they stop at the editor's own handler — and letting them update the
      // tracking would leave the merge on a re-picked action comparing against
      // the wrong previous action.
      if (
        path[0] !== row &&
        path[0].tagName !== "HA-AUTOMATION-ACTION-EDITOR"
      ) {
        return;
      }

      const value = ev.detail && ev.detail.value;
      if (
        !value ||
        typeof value !== "object" ||
        typeof value.action !== "string" ||
        !ACTION_RE.test(value.action)
      ) {
        return;
      }

      const previous = known.get(row);
      const name = canonical(value.action);

      // Capture runs before the parent's handler reads `ev.detail.value`, so
      // the stamp is written into the original event's value and core's own
      // update path carries it into the row. Re-dispatching a second event
      // from here was tried first and did not land (observed live, vm106).
      if (value.alias) {
        // Lowercase, as the save does: the row shows the name that will be
        // offered. Then replace only a name we stamped ourselves; the
        // author's Rename survives its own text.
        const lower = String(value.alias).toLowerCase();
        if (lower !== value.alias) {
          value.alias = lower;
        }
        if (previous && value.alias === canonical(previous)) {
          value.alias = name;
        }
        known.set(row, value.action);
        return;
      }

      value.alias = name;
      known.set(row, value.action);
    },
    { capture: true }
  );
})();
