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
 *    `alias: domain__service`, re-dispatched from the row exactly as the row's
 *    own Rename does — the parent editor already accepts that event.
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
 */
(() => {
  if (window.haAssistSkillsGrantNamer) {
    return;
  }
  window.haAssistSkillsGrantNamer = true;
  console.info("[Assist Skills] grant namer active");

  const DOMAIN = "ha_assist_skills";
  // Temporary instrumentation while this lands on vm106: answers where the
  // stamp dies — did the handler run, did it stamp, and did the row hold it.
  // Remove once the behaviour is confirmed.
  const DEBUG = true;
  const debug = (what, data) => {
    if (DEBUG) {
      console.info("[gsn]", what, data);
    }
  };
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
    "::slotted([slot='header']) { text-transform: lowercase; }",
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
    root.appendChild(style);
    debug("header lowered", {});
  };

  const plantInShadows = (host) => {
    let planted = 0;
    forEachShadow(host.shadowRoot ?? host, (r) => {
      if (r.querySelector("[data-gsn-style]")) {
        return;
      }
      const style = document.createElement("style");
      style.setAttribute("data-gsn-style", "");
      style.textContent = GSN_STYLE;
      r.appendChild(style);
      planted++;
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
        debug("dialog decorated", { planted: plantInShadows(host) });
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
    let decorated = 0;
    for (const host of hosts) {
      const form = findForm(host);
      if (form && ourSchema(form.step && form.step.data_schema)) {
        decorated += plantInShadows(host);
      }
    }
    if (decorated) {
      debug("dialog decorated (poll)", { hosts: hosts.length, planted: decorated });
    }
  };
  pollFlow();
  setInterval(pollFlow, 1000);

  // After the parent handler has run, ask the row itself what it holds: the
  // answer distinguishes "my stamp never reached itemChanged" from "the row
  // holds the alias and something downstream repaints the header".
  const verify = (row, intended) => {
    if (!DEBUG) {
      return;
    }
    setTimeout(() => {
      debug("verify", {
        intended,
        rowAction: row && row.action && row.action.action,
        rowAlias: row && row.action && row.action.alias,
      });
    }, 150);
  };

  window.addEventListener(
    "value-changed",
    (ev) => {
      const path = ev.composedPath();
      const row = path.find((el) => el.tagName === "HA-AUTOMATION-ACTION-ROW");
      const form = path.find((el) => el.tagName === "STEP-FLOW-FORM");
      // Logged before any gate: if an event from a row exists, we must see it
      // — with the gate inputs, so a failing gate is visible, not silent.
      if (row) {
        debug("row event", {
          schemaHit: ourSchema(form && form.step && form.step.data_schema),
          source: path[0] && path[0].tagName,
        });
      }
      if (!row || !form || !ourSchema(form.step && form.step.data_schema)) {
        return;
      }
      lowerHeader(row);
      debug("dialog event", {
        source: path[0] && path[0].tagName,
        value: ev.detail && ev.detail.value,
      });

      // Only events the row itself or its editor dispatch. Inner form-field
      // events (from the action's parameter UI) are also visible to capture —
      // they stop at the editor's own handler — and letting them update the
      // tracking would leave the merge on a re-picked action comparing against
      // the wrong previous action.
      if (
        path[0] !== row &&
        path[0].tagName !== "HA-AUTOMATION-ACTION-EDITOR"
      ) {
        debug("ignored: not a whole-row source", {});
        return;
      }

      const value = ev.detail && ev.detail.value;
      if (
        !value ||
        typeof value !== "object" ||
        typeof value.action !== "string" ||
        !ACTION_RE.test(value.action)
      ) {
        debug("ignored: no valid action in value", {});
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
          debug("lowercased alias", { to: lower });
        }
        if (previous && value.alias === canonical(previous)) {
          value.alias = name;
          debug("followed re-picked action", { to: name });
        }
        known.set(row, value.action);
        verify(row, value.alias);
        return;
      }

      value.alias = name;
      debug("stamped canonical name", { to: name });
      known.set(row, value.action);
      verify(row, name);
    },
    { capture: true }
  );
})();
