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
      // The integration's own schema is the fingerprint: a `capabilities`
      // section carrying an `actions` action-selector is ours by construction
      // (_SKILL_SCHEMA). Neither `domain` nor `handler` works here: in a
      // subentry flow both arrive as `[entry_id, subentry_type]` — observed
      // live on vm106, which is why every earlier gate silently failed.
      const ourSchema = (schema) => {
        if (!schema) {
          return false;
        }
        if (Array.isArray(schema)) {
          const hit = schema.find(
            ([key, sel]) => key === "capabilities" && sel && sel.type === "section"
          );
          if (hit && Array.isArray(hit[1].fields)) {
            return hit[1].fields.some(
              ([key, sel]) => key === "actions" && sel && sel.type === "action"
            );
          }
        }
        // Loose guard for a serialization difference, still only inside a
        // dialog that holds one of our action rows.
        const text = JSON.stringify(schema);
        return text.includes('"capabilities"') && text.includes('"actions"');
      };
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
