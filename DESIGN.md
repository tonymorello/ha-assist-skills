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
| **Declared capabilities** | a skill's `tools` field, compiled into `llm.Tool` objects on that bundle's API |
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
- Tools must be prefixed `{domain}__` and set `integration`; `Tool.parameters`
  (not `input_schema`), `ToolInput.tool_args` (not `tool_input`), and
  `ToolAnnotations` defaults are the *unsafe* case, so they are declared.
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

## Declared capabilities

A skill's procedure names actions; naming one is not the same as being able to
call it. On the live install Janet cannot reach `weather.get_forecasts`: the tool
that performs an action (`homeassistant__call_action`) lives only on core's
"Home Assistant" API row, which is `requires_admin=True` and which her profile
does not enable. The `assist` row she has gives one read-only tool and a YAML
overview of exposed entities; a weather entity's attributes carry no forecast, and
the `HassGetWeather` intent returns the entity's state. So a forecast is data no
read-only path produces.

So a skill may declare the action it needs. Authoring is its own step after the
procedure: an `ActionSelector` over every action Home Assistant knows, and the
declarations themselves in a template-backed editor — YAML parsed when the step is
submitted, Jinja rendered inside string values when the tool is called. Picking an
action drafts the declaration into the box (the action's required fields and its
target, as parameters; the tool's own description left blank, because only the
author knows when the assistant should reach for it); the author edits it and
submits the box.

```yaml
- name: Forecast
  description: Read a forecast from a weather entity
  action: weather.get_forecasts
  parameters:
    - name: entity_id
      description: the weather entity to read
      required: true
    - name: type
      description: how fine-grained the forecast should be
      required: true
      enum: [hourly, twice_daily]
  read_only: true
```

That becomes a tool named `ha_assist_skills__forecast` whose arguments are exactly
the fields the assistant is allowed to decide. `data` is the opposite half: fields
the author pins, so the answer never varies — and a field may be pinned *or*
offered, never both. `parameters` is validated against the action's own description
before anything is stored: an unknown field name, an `enum` value the action does
not offer, and a required field that is neither pinned nor offered are all refused
at save, because each of them would otherwise cost a call that fails every time
and a message in a conversation instead of a dialog.

The schema is built the way core's own tools build theirs (`components/config/llm.py`):
`probatio` markers carrying descriptions, `All(str, Strip, NonEmpty)` for open
strings and `All(str, Lower, In([...]))` for enumerated ones, called inside
`async_call` to validate and coerce what the model sent. Selectors do not belong in
a tool's `parameters` — they belong in config flows.

One action per declaration is the limit: an action with a response is a tool, and
a capability that needs several steps together is a script, which core already
exposes as `script__<name>` with the UI's code assistance and validation. This is
why the design no longer says "we execute nothing" — it says a skill grants itself
exactly the actions it names, and nothing else gains them. Enabling core's admin
API instead would give an assistant every action in the registry, and would fail
the whole turn for a non-admin caller because `requires_admin` is checked on the
*merged* API.

The rules that keep it small, in the order they are enforced:

1. **One name per bundle, at save.** A second skill that declares a name another
   row in the same entry already has is refused, and the message names the row
   that owns it. The friction is deliberate: it tells you the capability exists
   instead of letting you fork it silently.
2. **Skills reference, not re-declare.** A procedure says "call
   `ha_assist_skills__forecast-today`"; one row owns the definition. The index
   already lists names and descriptions, so the assistant knows what exists before
   it reads anything.
3. **Identical definitions across bundles collapse.** `Tool` declares equality as
   the dedupe mechanism (`helpers/llm.py`), so `SkillTool.__eq__` compares the
   action and its fields: `MergedAPI` hands the assistant one tool, not two
   namespaced copies. Different definitions stay separate and get namespaced —
   they are different capabilities.
4. **We prefix names ourselves.** Core rewrites a name only when two APIs collide,
   so an unprefixed name could shadow core's or Music Assistant's.

Two things are authored rather than guessed:

- **`read_only`.** `ToolAnnotations` defaults are the least safe case
  (write, destructive, open-world), so an undeclared query tool would be
  presented as something that changes the house.
- **The action id.** Checked at save against `helpers/service.
  async_get_all_descriptions(hass)` — the same registry `search_actions` reads —
  so a typo costs you in the dialog, not a silent failure in a conversation three
  days later. At call time the action is checked again: a row can outlive the
  integration that provided it, and the assistant is told that.

There is no YAML editor selector in 2026.12, so the field is a `TextSelector`
with `multiline: true`; the step parses it and refuses what it cannot read, and a
reconfigure starts from the stored list dumped back as YAML.

Capabilities are compiled per API instance, from the current rows — an edit takes
effect on the next prompt with no re-registration, the same way the reader reads
rows live.

## Storage

Skills are config subentries, so they are edited in the UI, backed up by Home
Assistant, and need no SSH, no file deploy, and no second store. A skill holds a
slug derived from its name, a description, a body, and optionally a list of
declared capabilities (`name`, `description`, `action`, `data`, `read_only`, and the
`parameters` the assistant may fill in). Its
name is stored once, as the row title; `slug` is kept because the assistant reads
skills by identifier and a name is not an identifier. A tool's name is stored
because it is authored text with no other home; its identifier is derived from it
the same way.

The entry's `api_id` is written once, at first setup, and never recomputed.
Renaming an entry changes the label an assistant sees and re-offers the same API
under the same id, so a selection made in an assistant's settings survives a
rename. Two entries whose titles slug alike get different ids (the second takes
its entry id as a suffix) instead of failing to register.

Entries written in the earlier shapes are flattened at setup, before anything is
offered: skills stored inside a set's data become rows; a row that still names a
set has the stale field stripped; an empty set row is retired. A set whose stored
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
- **B6 — declared capabilities.** Done in code: the capability step, drafted
  parameters, save-time action
  validation, per-bundle name uniqueness with the owner named, self-prefixed tool
  names, equality so two bundles wanting one capability offer it once, and
  annotations from the author's `read_only`. Aiming at the exact gap observed on
  VM106 — a voice assistant with no path to `weather.get_forecasts`. Not yet
  exercised in a live turn.
- **B7 — agents authoring skills, and a review surface.** Deferred until the next
  live run shows what agents actually want to write.

Deliberately not built: no shell or python runtime (a skill declares existing
actions; it does not run code), no execution sandbox, no directory scanning, no
per-agent binding, no `enabled` flag on a skill (the API row is the switch), no
set layer, no generic `run_action` tool that takes a raw action id — a model
invents ids, and `search_actions` is not available to a non-admin assistant to
correct it.

## Verification

`tests/` run against core 2026.12 in the ha-assist-memory venv — 141 tests: model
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
capability step drafting a declaration from an action's own description and
refusing parameters that action does not have, declared tools called
through a real service registry (fields passed through as authored, a response
asked for only when `supports_response` says there is one, a missing or failing
action reported as a message), equality and merge behaviour through
`llm.MergedAPI` (same declaration offered once, different definitions namespaced
and kept apart), the form refusing unparseable YAML, a non-list, an action the
registry does not know, and a name another row owns — with that row named — and a
strings-completeness guard (every error key has text, nothing unused, no angle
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
3. The bundle's row appearing in ha-local-openai's LLM API multi-select under its
   entry title, after this flattening. (It appeared for the per-set API before.)
4. The brand icon rendering after a restart — the files are in the path core
   reads, and nothing has observed it yet.
5. A declared capability in a live turn: the dialog accepting the YAML, the tool
   appearing in the model's tool list, and Janet using it to answer a forecast
   question instead of reading entity state.
6. Whether ha-local-openai renders a zero-argument tool schema the way its
   provider expects (the formatter reads `tool.parameters`; our tools are empty
   schemas).
7. Two bundles as two entries, end to end, including the id suffix on a title
   collision.

`manifest.json` requires 2026.12.0; `single_config_entry` was removed with the
set layer, since two bundles are two entries. No runtime deps.

## Status

Flattened, with declared capabilities and their parameters on top of it: 164 tests
passing locally. **The capability step has never been driven in a live dialog** —
no restart has happened since the tools work, so nothing has been observed on the
frontend, and no declared tool has been called in a conversation yet.
Everything on disk is on VM106 — the six modules, manifest, strings, translations,
brand assets — and every hash matches; one restart is what remains. That entry is
empty, so the flattening migration is a no-op and the worst case is a logged setup
error.

The first thing worth doing after the restart is declaring a forecast tool on a
weather skill and asking Janet what tomorrow looks like: that is the gap this
feature was aimed at, and nothing has exercised it yet.

Nothing is pushed: Git has no remote, and Gitea is Tony's call.
