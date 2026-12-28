# ha-assist-skills — the blueprint

Procedural knowledge for Home Assistant assistants. A skill is a procedure an
assistant reads when a task matches it: how to answer "what's the weather" here,
how the recycling actually works, what to check when the paper machine jams.
Home Assistant already knows the *facts*; this supplies the *know-how*.

The design rule, agreed before any code: **repurpose what Home Assistant
already exposes, and add only the missing half.** Scripts become tools natively
when exposed to a conversation agent, are UI-editable with validation, and are
versioned by the user. Blueprints do the same with hidden code. So skills never
bundle capabilities — they name them. This integration executes nothing.

## Shape

```
config entry: a bundle of skills — title = the name an assistant is offered
 │            data.api_id, written once at first setup
 └─ subentry "skill": title = the skill's name
 │   data: {slug, description, body}
 └─ one llm.API per entry   id=<the stored api_id>   name="Skills: <title>"
     ├─ api_prompt: the index — names + descriptions, never bodies
     └─ tools:      skills_read → the body, rendered at read time
```

Two bundles of skills are two entries. An assistant is *given* a bundle by
selecting "Skills: Kitchen" in its own LLM API settings. There is no per-agent
assignment here: the agent's API selection is the only switch, so there is one
source of truth and nothing to keep in sync.

## Why there is no set layer

The first shape had a `skill_set` subentry between the entry and the skills, and
each set registered its own API. It was removed on 2026-12-18, after the first
live run, because it turned out to be a home-made copy of something Home
Assistant already provides:

- **Grouping** is a config entry. "Several things of one kind" is exactly what
  entries are for — `local_openai_compatible` has one entry per connection, and
  each registers its own API for the same reason our bundles do.
- **Per-bundle toggling** is the same entry's API row. The set gave nothing to
  enable that the entry does not give.
- Its cost was real: a second subentry type, an extra field in the skill form
  whose dropdown offered *ids* rather than the set names ("value must be one of
  ['01MA53CA0DDERKD4E6MF1JCX1G']" on the live instance), an id that broke when a
  set was renamed, and housekeeping for rows whose set had been deleted.

The one thing the set layer was for — grouping skills so an assistant gets some
and not others — is what config entries are for. So a bundle is an entry, and the
only row type is a skill.

## What is native, and what is ours

| Layer | Where it lives |
|---|---|
| Capabilities (actions) | Home Assistant: `script__*`, entity actions, blueprints, `homeassistant__search_actions` |
| Tool contracts, API registry, merging | `helpers/llm.py` — `async_register_api`, `API`, `APIInstance`, `MergedAPI` |
| Enablement | the agent integration's multi-select, built from `llm.async_get_apis()` |
| **Bundles** | config entries — the unit a human manages and an assistant enables |
| **Granted actions** | a skill's `actions` list — the action ids, plus any field or target the author filled in while picking (pinned); the `llm.Tool` is built from core's action description at prompt time |
| **Skills** | config subentries of a bundle: add, edit, delete are native |
| **The index + the reader** | one `llm.API` per entry |

Verified against core 2026.12:
- `llm.async_register_api(hass, api)` accepts any API with a distinct `id` +
  `name` and returns an unregister callable → per-entry APIs are trivially legal.
- `local_openai_compatible/config_flow.py` builds its API multi-select from
  `llm.async_get_apis(hass)` (`label=api.name, value=api.id`) → our bundles appear
  as rows there. This is the toggle.
- Platform `llm_tools` attach to whichever core API is enabled, so they cannot be
  toggled per bundle. Per-bundle granularity requires per-bundle APIs.
- Tools set `integration`, or core files a repair issue
  (`components/llm/__init__.py::_async_report_tool_issues`). The `{domain}__`
  prefix is core's convention and what `ActionTool` grants inherit; core does not
  enforce it — across merged APIs a colliding tool name becomes `NamespacedTool`,
  and a name still colliding raises `ValueError: Merged tool names must be unique`
  (`helpers/llm.py:583`). The reader is plain `skills_read` by design: the index
  omits its name so that resolution handles a multi-bundle prompt.
  `Tool.parameters` (not `input_schema`), `ToolInput.tool_args` (not
  `tool_input`), and `ToolAnnotations` defaults are the *unsafe* case, so they
  are declared.
- There is **no YAML selector** in 2026.12; the script/automation YAML editor is
  dedicated frontend. The body is edited with `TemplateSelector()` — the only
  field in the flow system whose editor completes entity ids and checks the Jinja
  while typing (bayesian, template and history_stats use it in their own flows).
  Its validation is `cv.template`, which needs a hass in the running context, so
  a flow step validates it fine and a bare synchronous schema call cannot. It
  also strips around the body (`Template.template = template.strip()`): inner
  blank lines survive, surrounding ones do not. A malformed template fails the
  form server-side as `InvalidData` ("Schema validation failed") — the editor
  catches it while typing, so that path is a fallback, not the normal one.
- An integration may expose **several subentry types**, each getting its own
  "Add …" button on the integration page (mta: subway + bus; geocaching: code +
  tracked cache), and each subentry has `config_entries/subentries/update` and
  `/delete`, so per-item edit and delete are native. Rows are listed per entry
  without grouping by type — one more reason the grouping belongs on the entry.
- Subentry flows are reachable over REST too (`POST /api/config/config_entries/
  subentries/flow` with `{"handler": [entry_id, subentry_type]}`), which is how
  the add paths were exercised on the live instance without a browser.

## Why the index/reader split

Descriptions are routing hints: they are in every prompt the bundle is enabled
for, so they are capped and short. Bodies are read on demand, so they carry the
full procedure at zero prompt cost. Bodies may contain Jinja, rendered **when
read**, never in the index — live state in a skill costs nothing until that skill
is used. (`homeassistant__render_template` already exists; the reader rendering
just saves the model a turn.)

The entry bounds the prompt cost; the read bounds the body cost. That pairing is
the whole discipline.

## Granted actions

A skill's procedure names actions; naming one is not the same as being able to
call it. On the live install Janet cannot reach `weather.get_forecasts`: the tool
that performs an action (`homeassistant__call_action`) lives only on core's
"Home Assistant" API row, which is `requires_admin=True` and which her profile
does not enable. The `assist` row she has gives one read-only tool and a YAML
overview of exposed entities; a weather entity's attributes carry no forecast, and
the `HassGetWeather` intent returns the entity's state. So a forecast is data no
read-only path produces. Enabling core's admin API instead would give an assistant
every action in the registry, and would fail the whole turn for a non-admin caller
because `requires_admin` is checked on the *merged* API.

So a skill grants the action it needs. The grants box is Home Assistant's own
`ActionSelector` over every action the system knows: searchable by name or by
target, showing the action's real fields with their real controls. Nothing is typed
about a capability — no name, no description, no parameter list, and therefore
nothing to keep in sync when an integration changes its action.

The dialog is one screen: the skill's text, with the picker in a box below it
(`data_entry_flow.section(..., {"collapsed": ...})` — Home Assistant's own
expandable section, the same control integrations use for advanced options).
The flag follows the form's content: closed over nothing — a new skill, an
empty row — and open over picks the form is already carrying: a row's stored
grants, or a refused submit's. The collapsed default protects the reading
case; hiding the work in progress would not.
A picker step before the writing step was the earlier shape, on the reasoning
that a name cannot be known before its pick; what replaced it is the naming
rule: a grant becomes a tool named for the domain and method in one fixed
spelling (`weather.get_forecasts` becomes `weather__get_forecasts`), stated in
the box. A reference line under the procedure field once printed the exact
names wherever the flow knew them — an edit's stored grants, or a refused
submit's picks; it was removed as redundant, since the grant box shows the
rows and the frontend namer stamps their names on them. What replaced it —
a read-only mirror: an empty `available` section between the procedure and
the picker whose description was the tool list, built live from every
enabled bundle's stored rows — was itself removed in 0.8.0 as redundant:
with tools loading with the bundle, the picker shows each row's own
declaration and the declared tools ride every prompt anyway.
This is
the trade the collapsed box makes knowingly: a core form cannot re-render while
the author types, so a fresh pick's name appears after the save rather than as
it is made. A procedure that names something the picks cannot produce is still
caught — one submit, refusal, picks and reasons all still on screen. An edit
opens on the whole row, its identifier in the description, because one form
now holds both halves.

**What the human is shown.** The visible term for a config entry is "skill
set" (Tony, 2026-12-28): dialog strings, the README, and the core page all say
it. The core button label (`ui.panel.config.integrations.integration_page.add_entry`
— "Add entry") is not overridable from an integration, so `web/skill_set_page.js`
replaces that text inside the page element whose own `domain` is ours, and
nowhere else. Internal names stay neutral — `parse_bundle`, the `bundle_name`
key, the code's prose — because renaming them serves no reader.

**Moving a skill between sets.** The skill row's menu belongs to core
(`ha-config-sub-entry-row.ts`, frontend tag 20261223.0): devices, services,
entities, rename, delete — hardcoded, its handler switching on the values it
knows and ignoring anything else. That ignore is the extension point we use:
the page shim inserts a "Move skill" item and answers it, opening
a light-DOM overlay listing the other sets. Core has no move API, so the move is
the pair — `services.py` registers `move_skill` as add-to-target, remove-from-
source, carrying the row's data unchanged. What stops a move is the flow's own
rule: a name or identifier already taken in the destination, refused there so
two skills never arrive under one name the assistant routes on. Rows written
before slugs were stored hold none; those are told apart by name alone. When
there is no destination yet, the overlay opens the core add panel — clicking
the page's own button — and a watcher completes the move once the new set is
saved; a panel closed without one drops the promise, and nothing moved.

A row may overrule the derived name. Home Assistant's action editor has always
offered **Rename** and **Add note** on each row's menu, writing `alias` and
`note` into the action block — core stores them and builds nothing from them.
This integration consumes both: a Rename *is* the name the tool is
offered under, and a note joins the description the assistant reads, after the
pinned-parameters line. A name is refused rather than slugified — providers
accept only `[a-zA-Z0-9_-]{1,64}` (the grammar `llm_openai_compatible`
compiles to), and a procedure must name the exact string the tool is offered
under, so a silent rewrite would break the text that cites it.
Case is the one exception, corrected rather than refused: names are
normalised to lowercase at save (`normalize_tool_name` is the single point
both the flow and `offered_name` pass through), because providers differ on
case and a procedure should never guess which spelling it was typed in. A
name and its mixed-case twin are therefore the same name — the collision
check sees the normalised text either way. Names are one namespace per
bundle: two rows sharing a name, chosen or derived, would leave a procedure
unable to say which tool it means, so the save is refused with the colliding
name. An unnamed row keeps the derived name, and a stored alias that no longer
reads as a name (a hand-edited config) falls back to the derived one — reading
is forgiving where saving was strict. The block's other script mechanics
(`enabled`, `response_variable`) are still dropped: `alias` and `note` survive
because the author wrote them. Saving records the name either way: an unnamed
row is stored with the canonical name as its alias, so the row itself shows
what the assistant calls it and Rename is always the edit for it
(Tony, 2026-12-22). The stored name is byte-identical to what the fallback
would have produced — an annotation of the derivation, not a departure from
it; rows written before carry no alias and keep reading through the fallback.

Naming should not wait for the save, so the browser stamps it. The core action
editor offers no alias field and no hook, and an integration cannot replace the
element behind a selector — but an integration *can* ship frontend code: the
package serves `web/grant_namer.js` through `hass.http.async_register_static_paths`
and registers it with `frontend.add_extra_js_url`, the route custom panels take
(dynalite's `async_register_static_paths` is the built-in precedent). The script
listens for Home Assistant's `value-changed` events **in the capture phase** —
they are composed, so they cross shadow boundaries, but the parent's own row
handler (`ha-automation-sortable-list-mixin.ts`, `itemChanged`) calls
`stopPropagation()`, which makes a bubble-phase window listener blind to them:
observed live, the active module saw nothing until the phase changed. Capture
runs before any inner handler, so the stamp is written into the original event's
`detail.value` and core's own update path carries it into the row —
re-dispatching a second stamped event from the row does not land (observed
live), and inner form-field events are ignored by requiring the dispatch source
(`path[0]`) to be the row or its editor: the editor's `_onUiChanged` merges the
previous block's `alias` (a config key, `ACTION_ROW_CONFIG_KEYS`) into its
event, so only the two sources that carry the whole row may be stamped. The
script acts only when the composed path contains a `step-flow-form` whose
**step `data_schema` is our skill form** — a `capabilities` section carrying
an `actions` action-selector, which `config_flow._SKILL_SCHEMA` authors by
construction; the match is on the serialized JSON text, because the exact
structure of `data_schema` is a serialization detail and a structural
destructure threw live. Neither `domain` nor `step.handler` identifies the flow: a
subentry flow passes `[entry_id, subentry_type]` into both
(`dialog-data-entry-flow.ts:469` prefers `_params.domain` over the handler),
which silently failed every gate until observed live. A
`ha-automation-action-row` must also be in the path:
automations, scripts, and every other flow are untouched. A row whose action is a `domain.service` with
no alias gets `alias: domain__service`; an author's hand-set name is never
overwritten, and a name equal to this script's own derivation of the previous
action follows a re-picked action. The save stays the authority — it validates
a stamped name like any other — and `test_grant_namer` pins that the JS
derivation is the same expression as `model.tool_name`, because a silent drift
would show rows named one way and tools offered another.

Display: core paints the row header with `capitalizeFirstLetter` over whatever
the alias holds (`ha-automation-action-row.ts` render), so a stored lowercase
name still shows capitalized. The fix is **parent-side** (Tony's):
`text-transform` is an inherited property and inheritance crosses shadow
boundaries, so rules planted in the dialog host's shadow roots reach the rows
without their cooperation. The trigger is a slow poll of the host:
`dialog-data-entry-flow` is **persistent** inside `<home-assistant>` (path
`body/home-assistant/dialog-data-entry-flow`, present from page load, reused
for every dialog) — opening one mutates nothing any observer sees, and neither
a body/subtree `MutationObserver` nor a wrapped row connect hook ever fired
(verified live). When the host carries our schema fingerprint, two rules —
on the row host (inherited down into row shadows) and on `h3[slot="header"]`
— are planted into every shadow root inside it, idempotent per root. Rows use
`h3`, while `ha-form-expandable` slots a **div** for section titles, so a
broad `::slotted([slot='header'])` rule lowercased "Grant tool usage" too
(observed live; dropped). Scoped
to those selectors: labels, prose and other dialogs keep core's look; a flow
that happens to reuse the same host with action rows would share the styling,
which is accepted.

One trap found live: the section field must carry **no default**. The frontend's
initial-data builder (`compute-initial-ha-form-data.ts`) reads a field's
`suggested_value`, then its `default`, and only *then* recurses into an
expandable's children — so `default={}` seeds the box with `{}` and the inner
field's suggested value is never reached: an edit opened an empty box over rows
that did hold grants. With no default the builder recurses, fills the box from
the children's suggested values, and a submit that never opened the box simply
omits the key. `test_config_flow` pins the absence of the `default` key in the
serialized field.

A second trap, found the same way: a field's helper *inside a section* is read
(`show-dialog-sub-config-flow.ts:142` builds `sections.<name>.data_description.<field>`
from the field's path), but whether it is *shown* belongs to the element the
field's selector renders — and `ha-selector-action` declares no `helper`
property, so guidance written under that key is computed and discarded: invisible,
no error. The only prose an expandable box shows is its own section
description, rendered by `ha-form-expandable` as a plain single `<p>` under the
heading (no markdown, whitespace collapsed). That is where the Rename and
Add note instructions live, as one paragraph of plain prose — and
`test_strings` pins that those words stay there.

A field's helper text is read by the frontend as
`config_subentries.<type>.step.<step_id>.**data_description**.<field>` — singular
(`show-dialog-sub-config-flow.ts::renderShowFormStepFieldHelper`), with the step's
`description_placeholders` substituted, and the template selector renders it below the
editor (`ha-selector-template.ts`). The plural key parses, is never read, and the field
simply has no helper: that is why this integration shipped guidance on three screens
that nobody could see. There is no runtime validator for strings.json, so nothing fails
when the key is wrong — hence a test that asserts the key name and that every labelled
field has a helper.

The same strings are parsed as **ICU messages** by `localize()`, so a literal brace is
an argument and the whole string renders as "Translation error: MALFORMED_ARGUMENT".
A Jinja example in the procedure helper (`{{ states('number.water_heater') }}`) did
exactly that; the example is gone and the rule is stated in words instead. Home
Assistant's own strings contain no literal braces — zero occurrences across every
`strings.json` in the installed package — so a test now refuses any brace that is not
one of the four names the flow supplies.

**Dialog text is one or two sentences** (Tony, 2026-12-18: "they take up half the
space and no one is going to read them"). A step description says what the screen is
for and nothing else; a field helper states only the limit and the one fact that
changes what you type. The reasoning behind a rule lives here, not in the dialog. The
limits themselves stay stated — a strings test requires `64 characters`,
`200 characters`, `20000 characters` and `8 actions` to appear somewhere.

What the author filled in while picking is kept, and it is a decision: that field,
or that target, is removed from what the assistant may supply and the action is
called with the author's value. Leaving a field out leaves it the assistant's, taken
from what the action documents. The rule is one thing in both directions — filled in
means decided — and it is why the value cannot stay in the parameters: offering a
field the call then overrides reads to the model as a choice it made. The description
says what was decided instead, whether or not the action documents itself, and it
says it in values, not in our representation: an entity id on its own (it carries
its domain), a device/area/floor/label named by its kind, `exclude` as "everything
except", a list of numbers kept bracketed because it is one value. A model repeats
what it is shown, so a Python repr in a description can come back as a dict. A
capability that needs several steps together, or a value that follows from state,
is a script.

An edit hands the picker back what the row already grants, in the picker's own
shape — a sequence of script actions, each naming itself with an `action` key, the
key core reads when it prepares a call (`helpers/service.py:275`). What we store and
what the editor reads are the same shape, `Grant.as_config`, keeping only `action`,
`data` and `target`: the script noise an action block may carry (`alias`, `note`,
`enabled`, `response_variable`) says nothing about a capability. Rows written before
values were kept hold bare ids and still parse (`model.grants_of_row`). Passing bare
ids where the editor expects action blocks opens it on an empty list: the dialog
shows no grants and no way to add one, while the row still holds them — the first
edit of a granted skill would then take the grants away, and a target chosen in the
picker would vanish on the next save. Both directions have tests.

The tool is built when the assistant is asked, from the same cache
`helpers/llm.py:789-848` reads (`async_get_cached_service_description`): the
action's fields with the selectors it declares, its target constraints, and whether
it returns a response. It carries the action's own name with `.` replaced by `__`
— core's convention — so a procedure written as `weather.get_forecasts` and the
tool list agree without anyone translating between them. The index prints exactly
that name, under the skill that grants it — a list of tool names above the skill list
reads as another skill and says nothing about which procedure decides when to call
one.

Two things the cache does not give us are handled rather than hidden:

- **Description.** Only 88 of the live registry's 423 actions carry prose, and 36
  carry field descriptions. Where the registry is silent, the description is
  assembled from the action's own schema: what it calls, which fields are required,
  what values a select field offers, whether an answer is returned. Mechanical on
  purpose — it states what the tool needs and leaves *when* to use it to the
  skill's procedure, which is the half only a human can write.
- **`read_only`.** `ToolAnnotations` defaults are the least safe case (write,
  destructive, open-world), and a grant has no author to ask. Core's own
  `ActionTool` ships those defaults too, so a granted action is presented as
  possibly destructive, which is the honest answer for an arbitrary action. A skill
  that needs a capability asserted as safe is a script.

The rules that keep it small, in the order they are enforced:

1. **A name means one tool, at save.** Identity is the offered name plus the
   declaration — the action id and its fixed parameters (`model.declaration_key`,
   canonicalised JSON so key order cannot fake a difference). Two skills writing
   the same declaration are not a collision: it is a *redeclaration*, modular
   sharing, kept in each row so the capability survives the deletion of either;
   identical copies collapse when the bundle is offered (Tony, 2026-12-28). The
   same name claimed with a different declaration is refused, and the message
   names the row that owns the name — the author either renames or matches the
   existing declaration.
   *Variants were considered and rejected* (Tony, 2026-12-18): two skills pinning the
   same action to different values — `type=hourly` and `type=twice_daily`, say — under
   one name could not exist, because a model cannot route two functions that share one
   name (LiteLLM tolerates it — probed, HTTP 200 — the OpenAI spec does not). Under
   distinct names they are now allowed (the 2026-12-28 ruling narrows the refusal to
   the name), but the answer is still to leave the differing field open: one tool, the
   enum carries both choices, the procedure says which to ask for. A pin means
   *decided*; something the model is meant to choose is not a pin. Where two variants
   genuinely differ in what they do, they are two scripts.
2. **Skills name only what they may call.** A procedure names the tools its own
   skill declares, or tools Home Assistant offers globally; naming another skill's
   tool is an authoring error — read that skill, or redeclare the tool identically.
   The index lists each skill's names under that skill, so the assistant knows what
   exists before it reads anything.
3. **Existence, at save and at call.** The step checks the id against
   `helpers/service.async_get_all_descriptions(hass)` — the same registry
   `search_actions` reads — so a typo costs a dialog, not a silent failure three
   days later. At call time the registry is checked first: a row outlives the
   integration that provided its action, and the assistant is told that a human needs
   to correct the skill.
4. **Grants are compiled per API instance**, from the current rows: an edit changes
   what the next prompt offers with no re-registration, and an action that is gone
   simply stops being offered.
5. **Equality is the tool identity.** `MergedAPI` dedupes merged tools by equality,
   so a tool redeclared across bundles hands the model one copy, not two namespaced
   duplicates; the same action pinned differently stays two tools with two names.

**When a tool enters.** With the bundle. An instance offers the reader and every
tool the bundle's skills declare, deduplicated at load by name plus declaration,
so two skills redeclaring one tool hand the model a single copy while each row
keeps its own. A read-gated variant shipped in 0.7.0 — tools joining the session
at the read through core's `current_chat_log` contextvar — and the live test on
VM106 settled it: the agent integration builds its request shape once per turn,
so a tool appended mid-turn never reaches the wire in that turn, and a model
shown the name only in a tool result does not call it. Eager loading is the
honest contract: what the index lists is on the wire from the first request, and
a skill stays self-contained because its declaration lives in its own row.

Calling it follows core's own `CallActionTool`: the fields go as the action's data,
the target goes as `target` — so an area or a device becomes its entities the way a
script's target does — a response is asked for only where `supports_response` says
the action can give one, and the answer comes back under `response`, the key core
uses. A bad field or a failing action returns a tool error naming the field or the
action; the model's mistake stays the model's to correct, and the house's stays a
human's to see.

One action per grant is the limit: a capability that needs several steps together is
a script, which core already exposes as `script__<name>` with the UI's code
assistance and validation. That is why the design no longer says "we execute
nothing" — it says a skill grants itself exactly the actions it names, and nothing
else gains them.

## Storage

Skills are config subentries, so they are edited in the UI, backed up by Home
Assistant, and need no SSH, no file deploy, and no second store. A skill holds a
slug derived from its name, a description, a body, and optionally an `actions` list
of `domain.action` ids. Its name is stored once, as the row title; `slug` is kept
because the assistant reads skills by identifier and a name is not an identifier.
Nothing else about a grant is stored: it has no authored text, and the registry is
its source, so a second copy would only be a thing to keep in sync.

The entry's `api_id` is written once, at first setup, and never recomputed.
Renaming an entry changes the label an assistant sees and re-offers the same API
under the same id, so a selection made in an assistant's settings survives a
rename. Two entries whose titles slug alike get different ids (the second takes
its entry id as a suffix) instead of failing to register.

Entries written in the earlier shapes are flattened at setup, before anything is
offered: skills stored inside a set's data become rows; a row that still names a
set, or carries the 0.4.0 `tools` declarations nothing reads now, has the stale
field stripped; an empty set row is retired. A set whose stored
list holds anything invalid is left untouched and reported, rather than
half-migrated, so nothing is ever stored twice — what a broken skill should
become is a human's call.

The fork we deliberately took: review is UI-only, no `git diff`, and bodies ride
in `.storage`. If bodies grow or review-by-diff matters, bodies move to a store
(SQLite, as the banks do) with metadata left in the row. Nothing in the read path
changes — `model.parse_bundle` is already the only reader.

## Bricks

- **B1 — the entry and its rows.** Done, then simplified: the entry now names a
  bundle and registers one API.
- **B2 — skill CRUD.** Done. Each skill is a subentry: add-skill is its own
  button, edit and delete are native row actions. Separate fields, validation
  naming the field that failed; a renamed skill follows its new slug.
- **B3 — the per-entry API.** Done. Index prompt, one reader tool, render-on-read,
  a registry that re-syncs on rename. The reader reads rows live rather than from
  a snapshot: authoring a skill touches nothing the API holds, so a cached list
  would offer a skill that has since been edited or removed.
- **B4 — deploy one real bundle through Janet.** Done on VM106 (the `homeassistant`
  VM on Britannia, pve01), 2026-12-18: a "Weather" bundle with one skill
  ("Weather today"), enabled on Janet. A voice turn ("How's the forecast looking
  for tomorrow?") produced `skills_read {skill: weather-today}` → the body
  rendered with live data (`sun.sun` = above_horizon, next setting 22:13) → she
  then called `homeassistant__GetLiveContext` naming the weather entity the skill
  pointed at. The index reached the prompt, the read happened on demand, and the
  render was real. What she did next was hers, not ours: she answered from the
  prior turn's current conditions rather than fetching tomorrow's forecast —
  steering, not a defect in the mechanism.
- **B5 — flatten.** Done in code, awaiting a live pass: the `skill_set` type is
  gone, skills are subentries of the entry, one API per entry, and the
  migration/orphan bookkeeping above replaces the rules that tracked sets.
- **B6 — granted actions.** Done in code: the grants box as core's own action
  picker, the action stored with whatever the author filled in and those values
  pinned — absent from the parameters and stated in the description — tools built at
  prompt time from the registry's cached description, and the index printing each
  grant under the skill that grants it (kebab-case skill ids, core's
  `{domain}__{name}` for callables), a description assembled where the registry is
  silent, the target passed through for core to resolve, responses asked for only
  where the action can answer, per-bundle name uniqueness with the owner named —
  an identical redeclaration accepted as sharing (0.7.0), the
  action's own name as the tool name, equality so two bundles redeclaring one tool
  offer it once, and existence checked at save and at call. Aiming at the exact gap
  observed on VM106 — a voice assistant with no path to `weather.get_forecasts`.
  Not yet exercised in a live turn at the time of writing; since proven —
  the live run recorded in Status below called a granted action end to end.
- **B8 — tools coupled to the skill.** Reverted to eager loading (0.8.0, Tony's
  decision 2026-12-28 after the VM106 trace): the identity ruling stands —
  identity is name plus declaration (`declaration_key`), identical redeclaration
  is sharing collapsed at load, a differing declaration is refused at save naming
  the owner — but the tools load with the bundle instead of entering at the
  read. The read-gate's same-turn call required the agent integration to rebuild
  its tool list mid-turn; our fork snapshots it once per turn, so the join was
  invisible on the wire. Rejected as over-engineering: an author reading
  `read_skill` should not be a precondition for a call that the index already
  announced.
- **B7 — agents authoring skills, and a review surface.** Deferred until the next
  live run shows what agents actually want to write.

Deliberately not built: no shell or python runtime (a skill declares existing
actions; it does not run code), no execution sandbox, no directory scanning, no
per-agent binding, no `enabled` flag on a skill (the API row is the switch), no
set layer, no generic `run_action` tool that takes a raw action id — a model
invents ids, and `search_actions` is not available to a non-admin assistant to
correct it.

## Verification

- `tests/` run against core 2026.12 in the ha-assist-memory venv — 200 tests: model
validation and slug rules, reading rows, the flattening plan, index composition
(bodies absent, and the capability note only when a skill declares one), reference
resolution, render-on-read with a real `HomeAssistant`, the reader's error paths and its live reads after an edit or a
deletion, the registry's single API and its behaviour across a rename, the
housekeeping against a recording config-entry stand-in (including the api_id
being written once and a colliding second entry getting its own id), the flow
steps driven directly (`test_flow_steps.py` — a subentry flow needs only
`handler`, a `context` carrying `source` and a hass whose
`config_entries.async_get_known_entry` resolves the entry), the form schemas
serialized exactly as core serializes them for the frontend, the template field
accepting markdown-with-Jinja and rejecting Jinja that cannot parse, the
grants keeping the id picked and whatever the author filled in — a filled field
is absent from the model's schema and the call uses the author's value,
the form refusing a value that is not an action id, an action the registry does not
know, a name claimed as a different tool than its owner declares — naming that
owner — and more than the cap, while the identical redeclaration is accepted as
sharing, tools loaded with the bundle: an instance offers the reader and every
declared tool, two skills redeclaring one tool offer it once,
granted tools built against a real service registry and called through it
(the action's own fields and selectors offered, the target passed as a target and
reaching the handler that way, a response asked for only when `supports_response`
says there is one, an action that is gone or a failing action reported as a message
naming the action), the OpenAPI a provider is actually sent for a synthesised tool
(with core's own selector serializer), equality and merge behaviour through
`llm.MergedAPI` (the same grant offered once, and the merged instance keeping a
serializer), the index naming a grant by exactly the name the tool is offered
under, and a strings-completeness guard (every error key has text, nothing unused, no angle
brackets, every placeholder is one the flow supplies, and the limits stated in the
messages are the limits the code enforces).

Fixed after live click-throughs on VM106, 2026-12-18 — three defects, none of
them reachable by the tests that existed at the time:

1. Submitting the add-skill form raised `AttributeError: 'Skill' object has no
   attribute 'set'`: the stored dict was built by iterating the stored key tuple
   through `getattr()` on the validated skill, and the set id is not one of the
   skill's fields. The data is now written field by field.
2. A skill that was added successfully then disappeared from the page — and the
   migrated skill too. `ConfigSubentry.data` is a `MappingProxyType`, which is a
   `Mapping` but **not** a `dict`, so every `isinstance(data, dict)` read saw an
   empty row; an empty skill row looks like a skill with nothing in it, which is
   what the startup housekeeping deletes. Rows are now read through one mapping
   helper (`model._data_of`). This also meant no bundle could ever offer a skill:
   the reader would have found nothing to index. Verified fixed on the live
   instance: a skill created over REST survived `POST /api/config/config_entries/
   entry/<id>/reload` and is present in `.storage/core.config_entries`.
3. The skill form's "set" dropdown offered subentry ids, not names. That field
   is gone with the set layer.
4. Setup raised `AttributeError: 'ConfigEntries' object has no attribute
   'entries'`. Core keeps entries in a private `_entries` and exposes
   `async_entries(domain)`; the collision check used an attribute that does not
   exist. The suite stayed green because the test stand-in had implemented the
   expected API rather than core's — a stub only proves code against the API it
   actually implements, so `RecordingConfigEntries` now mirrors
   `async_entries(domain)` and every other core accessor used was re-audited.

The test fixtures hold row data as `MappingProxyType`, exactly as core does, and
edits in tests rebuild the row rather than mutate it (`conftest.replace_row`)
because core's rows are immutable; `conftest.drop_field` builds a row without a
key, which is what a cleanup writes. The error mapping that picks which message a
refusal shows matches the model's quoted field names exactly rather than loose
words, and a missing description has its own message instead of the generic one.

Also fixed on 2026-12-18, outside the code: brand assets (`icon.png`,
`icon@2x.png`) had been deployed to `custom_components/brand/`. Core serves a
custom integration's images from `Path(integration.file_path)/brand`
(`components/brands/__init__.py`), so they belong inside the integration
directory. A hash match on the deployed files proves disk state, not UI state —
which is why "deployed" now means every affected path, checked.

Still unproven:
1. A body that cannot render (a template error at read time) reporting as a
   human-fixable message rather than poisoning the turn.
2. Whether the template field's editor completes entity ids in a subentry dialog
   (core uses the selector in other integrations' flows; our own dialog is
   unconfirmed).
3. The brand icon rendering after a restart — the files are in the path core
   reads, and nothing has observed it yet.
4. Two bundles as two entries, end to end, including the id suffix on a title
   collision.

Resolved by the live run recorded in Status below: the bundle's row appearing in
ha-local-openai's LLM API multi-select after the flattening (it was ticked on
Janet as `ha_assist_skills_assist-skills`), a granted action in a live turn, and
a synthesised description being enough for a model to pick the action and the
right enum value.

`manifest.json` requires 2026.12.0; `single_config_entry` was removed with the
set layer, since two bundles are two entries. No runtime deps.

## Status

200 tests pass locally; the flow is driven directly, including the single-screen
form and the collapsed box, and
the strings guards assert the keys the frontend reads (including `sections.*`)
and that no value carries a literal brace.

Verified live, end to end (Tony's trace, 2026-12-18T22:51:32Z → 22:51:49Z,
conversation `01MA5NMYBD4JT9YD7FBP0XB2RH`, office satellite): "What's the forecast
for the next couple hours?" → `skills_read {skill: weather}` → the rendered
procedure (sunset and sunrise were templated at read time) →
`weather__get_forecasts` with `tool_args: {type: hourly}` and **no target**, answered
from the pinned entity in 40 ms → speech that matched the returned hours. The pin,
the tool name, the choice of `hourly` over `twice_daily`, and the tone line all held.

That run also shows the cost of a grant honestly: `hourly` returns the whole horizon
the entity offers — 155 entries, ~50 KB — for a question about two hours. A pin fixes
the target, not the horizon. Trimming to N hours is a script, which is the path this
design already points at for derived or multi-step capability.

Unverified, in order of importance:
- the page shim — the "Add skill set" label, the inserted Move item, and the
  overlay — and the `move_skill` service have not been exercised in a browser
  at all; their backend pair (add and remove) is core's, and the menu's
  ignore-unknown behavior is read from source, not proven live;
- the box opened by a row's grants, and the hidden "Response variable" row —
  both ride proven mechanisms (the `expanded` serialization is asserted, the
  planted-style rail is proven live) but neither has been seen in a browser
  yet;
- `read_only` for a grant-only tool, which has no author to ask;
- two bundles pinning one action to different targets: core merges tools by equality,
  so one pin would survive. Not exercised.

Deployed to VM106 as 0.5.9, hash-verified file for file. Stored rows are untouched
by the merged dialog: nothing in a row says which dialog wrote it, and the edit
opens on the whole row from what is stored.

Publishing: GitHub, decided 2026-12-22 (`tonymorello/ha-assist-skills`, public)
with `hacs.json` and the house badge pattern; release tag `v0.6.0`, branches
`main` (default) + `dev`. `dev` carries 0.7.0 and 0.8.0 and is pushed to
`github/dev`; the 0.8.0 tag and the merge to `main` remain Tony's call — a
push to `main` is an update request to everyone who installed it.
