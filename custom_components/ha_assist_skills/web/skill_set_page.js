/**
 * ha-assist-skills — the skill set page
 * (c) 2026 Antonio Morello — MIT license
 *
 * Two decorations on this integration's own page (Settings → Devices &
 * Services → Assist Skills), and nowhere else:
 *
 *  - The core button for a new set reads "Add skill set". The label is core's
 *    (`ui.panel.config.integrations.integration_page.add_entry`) and an
 *    integration cannot rename core strings, so the text is replaced here —
 *    only inside the page element whose own `domain` is ours.
 *  - Each skill row's menu gains "Move skill" (with the swap icon, styled by
 *    the same MDI library the core items use). The menu belongs
 *    to core (`ha-config-sub-entry-row.ts`): devices, services, entities,
 *    rename, delete — with no extension point. Its handler switches on the
 *    values it knows and ignores anything else, so an inserted item is safe to
 *    answer here. Rows are scoped by their own `entry.domain` — they render
 *    inside `ha-config-entry-row`, nested in the page's shadow, and other
 *    integrations have subentry rows that must stay untouched. Choosing the
 *    item opens a small overlay listing the other sets; the move itself is one
 *    call to the integration's `move_skill` service, which refuses a name or
 *    identifier already taken in the destination — and that refusal is what
 *    the overlay then shows. When there is no other set yet, the item opens
 *    the core add panel (clicking the page's own button) and completes the
 *    move when the new set is saved. Nothing here is authoritative: the
 *    service is.
 *
 * Same rails as grant_namer.js: extra frontend JS, shadow walking, re-check on
 * mutation. The overlay lives in the light DOM on purpose — a shadow re-render
 * of the page cannot strand a dialog inside it.
 */
(() => {
  if (window.haAssistSkillsSetPage) {
    return;
  }
  window.haAssistSkillsSetPage = true;

  const DOMAIN = "ha_assist_skills";
  const PAGE = "ha-config-integration-page";
  const ROW = "ha-config-sub-entry-row";
  const MOVE_VALUE = "gsn-move";
  const ADD_OLD = "Add entry";
  const ADD_NEW = "Add skill set";
  const MOVE_LABEL = "Move skill";
  // The menu's own items name icons as SVG paths (`ha-svg-icon slot="icon"
  // .path=…`), and the MDI constants are bundled modules extra JS cannot
  // import — so the one path is embedded. Path data from @mdi/js v7.4.47
  // (mdiSwapHorizontal), Apache-2.0; the frontend bundles the same library,
  // so it renders like the Rename and Delete icons beside it.
  const MOVE_PATH = "M21,9L17,5V8H10V10H17V13M7,11L3,15L7,19V16H14V14H7V11Z";

  const forEachShadow = (root, fn) => {
    fn(root);
    for (const el of root.querySelectorAll("*")) {
      if (el.shadowRoot) {
        forEachShadow(el.shadowRoot, fn);
      }
    }
  };

  const theHass = () => {
    const app = document.querySelector("home-assistant");
    return app && app.hass;
  };

  // --- when there is nowhere to move yet --------------------------------------
  // With exactly one set the page's own add button opens the core flow
  // dialog — the same click the human would make — and the watcher below
  // completes the move the moment the new set is saved. If the dialog closes
  // without one, the promise is dropped: nothing moved, nothing lost. The
  // dialog element is `dialog-data-entry-flow` (frontend 20261223.0).

  let pendingMove = null;
  let lastPage = null;

  const hasFlowDialog = () => {
    let found = false;
    forEachShadow(document.body, (root) => {
      if (root.querySelector("dialog-data-entry-flow")) {
        found = true;
      }
    });
    return found;
  };

  const checkPending = async () => {
    if (!pendingMove) {
      return;
    }
    const want = pendingMove;
    if (!hasFlowDialog()) {
      // Abandoned — forgiven only after a grace for the dialog to open.
      if (Date.now() - want.since > 5000) {
        pendingMove = null;
      }
      return;
    }
    const h = theHass();
    if (!h) {
      return;
    }
    let entries;
    try {
      entries = await h.callWS({ type: "config_entries/get", domain: DOMAIN });
    } catch (err) {
      return;
    }
    const fresh = (entries || []).find(
      (e) => e.entry_id !== want.entry_id && e.source === "user"
    );
    if (!fresh) {
      return;
    }
    pendingMove = null;
    try {
      await h.callService(DOMAIN, "move_skill", {
        entry_id: want.entry_id,
        subentry_id: want.subentry_id,
        target_entry_id: fresh.entry_id,
      });
    } catch (err) {
      // The new set took this skill's name, so the ordinary rule refused the
      // move and the skill stays where it was. Both sets are editable now;
      // that is the way to resolve it.
    }
  };

  // --- the move overlay -------------------------------------------------------
  // A plain light-DOM overlay: the core dialog helpers are bundled modules,
  // out of reach from extra JS, and a picker over a handful of names does not
  // need one. The overlay is built only when there is something to pick; the
  // lone-set case goes straight to the add panel (its appearance is the
  // feedback) and errors go to a notice that fades — no intermediate flashes.

  const notice = (text) => {
    const el = document.createElement("div");
    el.textContent = text;
    el.setAttribute(
      "style",
      "position:fixed;top:16px;left:50%;transform:translateX(-50%);z-index:1100;" +
        "background:var(--card-background-color,#1c1c1c);" +
        "color:var(--primary-text-color,#fff);padding:10px 16px;border-radius:8px;" +
        "font-size:14px;box-shadow:0 4px 16px rgba(0,0,0,.4);max-width:80vw"
    );
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 4000);
  };

  const listTargets = async (row) => {
    // `config_entries/get` with a domain filter — the call core's own
    // `getConfigEntries` data helper makes (`hass.callWS` is the
    // documented one-shot; there is no `connection.callMessage`).
    const entries = await theHass().callWS({
      type: "config_entries/get",
      domain: DOMAIN,
    });
    return (entries || []).filter((e) => e.entry_id !== row.entry.entry_id);
  };

  const openMove = async (row) => {
    const hass = theHass();
    const sub = row.data && row.data.subEntry;
    if (!hass || !sub) {
      return;
    }

    let targets;
    try {
      targets = await listTargets(row);
    } catch (err) {
      notice(`Could not list the skill sets: ${err.message || err}`);
      return;
    }

    if (!targets.length) {
      // No destination exists: open the add panel through the page's own
      // button — the panel opening is the feedback — and the watcher moves
      // the skill when the set is saved.
      const button = lastPage && lastPage.__gsnAddButton;
      if (!button) {
        notice("There is no other skill set to move to yet.");
        return;
      }
      pendingMove = {
        entry_id: row.entry.entry_id,
        subentry_id: sub.subentry_id,
        since: Date.now(),
      };
      button.click();
      return;
    }

    const overlay = document.createElement("div");
    overlay.setAttribute(
      "style",
      "position:fixed;inset:0;z-index:1000;background:rgba(0,0,0,.5);" +
        "display:flex;align-items:center;justify-content:center"
    );
    const card = document.createElement("div");
    // Core dialog numbers, read from the live bundle on vm106: content
    // padding `--dialog-content-padding` falls back to `--ha-space-6` (24px),
    // radius to `--ha-border-radius-3xl` (24px), the small preset is 320px.
    // Using the variables means the overlay tracks the theme, not a frozen copy.
    card.setAttribute(
      "style",
      "background:var(--card-background-color,#fff);color:var(--primary-text-color,#222);" +
        "border-radius:var(--ha-dialog-border-radius,var(--ha-border-radius-3xl,24px));" +
        "padding:var(--dialog-content-padding,var(--ha-space-6,24px));" +
        "min-width:min(320px,90vw);max-width:90vw;" +
        "max-height:80vh;overflow:auto;box-shadow:0 8px 24px rgba(0,0,0,.4)"
    );
    const title = document.createElement("div");
    title.setAttribute(
      "style",
      "font-weight:500;font-size:16px;margin-bottom:var(--ha-space-4,16px)"
    );
    title.textContent = `Move "${sub.title}" to another skill set`;
    const body = document.createElement("div");
    card.appendChild(title);
    card.appendChild(body);
    overlay.appendChild(card);
    overlay.addEventListener("click", (ev) => {
      if (ev.target === overlay) {
        overlay.remove();
      }
    });
    document.body.appendChild(overlay);

    for (const target of targets) {
      const item = document.createElement("div");
      item.setAttribute("role", "button");
      item.setAttribute(
        "style",
        "padding:12px;cursor:pointer;border-radius:8px"
      );
      item.textContent = target.title || target.entry_id;
      item.addEventListener("mouseenter", () => {
        item.style.background = "var(--dark-hover-color, rgba(0,0,0,.08))";
      });
      item.addEventListener("mouseleave", () => {
        item.style.background = "";
      });
      item.addEventListener("click", async () => {
        try {
          await hass.callService(DOMAIN, "move_skill", {
            entry_id: row.entry.entry_id,
            subentry_id: sub.subentry_id,
            target_entry_id: target.entry_id,
          });
          overlay.remove();
        } catch (err) {
          body.textContent = err.message || String(err);
        }
      });
      body.appendChild(item);
    }
  };

  // --- the row menu -----------------------------------------------------------
  // The item goes in before "Rename"; the dropdown's own `wa-select` is
  // answered for our value only, and the core handler ignores what it does not
  // know. Insertion is idempotent because lit re-renders the menu. The scope
  // is the row's own entry (`entry.domain`): the rows render inside
  // `ha-config-entry-row`, a shadow nested in the page's, and other
  // integrations have subentry rows too — theirs must stay untouched.

  const decorateRow = (row) => {
    if (!row.entry || row.entry.domain !== DOMAIN) {
      return;
    }
    const root = row.shadowRoot;
    if (!root) {
      return;
    }
    const dropdown = root.querySelector("ha-dropdown");
    if (!dropdown) {
      return;
    }
    if (!dropdown.querySelector(`ha-dropdown-item[value="${MOVE_VALUE}"]`)) {
      const item = document.createElement("ha-dropdown-item");
      item.setAttribute("value", MOVE_VALUE);
      const icon = document.createElement("ha-svg-icon");
      icon.setAttribute("slot", "icon");
      icon.setAttribute("path", MOVE_PATH);
      icon.path = MOVE_PATH; // the lit property; the attribute covers first paint
      item.appendChild(icon);
      item.appendChild(document.createTextNode(MOVE_LABEL));
      const rename = dropdown.querySelector(
        'ha-dropdown-item[value="rename"]'
      );
      dropdown.insertBefore(item, rename || dropdown.firstChild);
    }
    if (!row.__gsnMoveListener) {
      row.__gsnMoveListener = true;
      dropdown.addEventListener("wa-select", (ev) => {
        const item = ev.detail && ev.detail.item;
        if (item && item.value === MOVE_VALUE) {
          openMove(row);
        }
      });
    }
  };

  // --- the page ---------------------------------------------------------------
  // Scoped by the page element's own `domain`: on every other integration's
  // page this code reads the element, finds it is not ours, and does nothing.

  const decoratePage = (page) => {
    if (page.domain !== DOMAIN) {
      return;
    }
    const root = page.shadowRoot;
    if (!root) {
      return;
    }
    lastPage = page;
    for (const button of root.querySelectorAll("ha-button")) {
      const label = button.textContent.trim();
      if (label === ADD_OLD) {
        button.textContent = ADD_NEW;
        page.__gsnAddButton = button;
      } else if (label === ADD_NEW) {
        // Keep the live reference: lit re-renders replace the element.
        page.__gsnAddButton = button;
      }
    }
  };

  // `querySelectorAll` does not cross shadow boundaries, and the skill rows
  // live in `ha-config-entry-row` — a shadow nested inside the page's. So
  // every shadow the walk enters is searched for rows too; the row's own
  // entry property scopes them, and the shadow-root walk is what reaches the
  // nested ones.
  const scan = () => {
    forEachShadow(document.body, (root) => {
      for (const page of root.querySelectorAll(PAGE)) {
        decoratePage(page);
      }
      for (const row of root.querySelectorAll(ROW)) {
        decorateRow(row);
      }
    });
  };

  // The page element appears when the route opens, and its rows render a
  // moment later; a mutation observer plus a slow re-check covers both, and
  // lit's own re-renders (which drop the inserted item) are picked up the same
  // way. Every operation here checks before it changes, so re-scanning is
  // harmless. The pending-move watcher rides the same interval.
  new MutationObserver(scan).observe(document.body, {
    childList: true,
    subtree: true,
  });
  setInterval(() => {
    scan();
    checkPending();
  }, 1000);
  scan();
})();
