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
config entry: Assist Skills (one, confirm-only)
 └─ subentry "skill_set": title + description (a routing hint, capped)
     └─ skills: [{name, slug, description, body}]        ← stored in the subentry
 └─ per set → one llm.API  id=ha_assist_skills_<slug>  name="Skills: <Set>"
     ├─ api_prompt: the set's index — names + descriptions, never bodies
     └─ tools:      skills_read → the body, rendered at read time
```

An assistant is *given* a set by selecting "Skills: Kitchen" in its own LLM API
settings. There is no per-agent assignment in this integration: the agent's API
selection is the only switch, so there is one source of truth and nothing to
keep in sync. That is simpler than ha-assist-memory's banks, which need agent
binding because memory is scoped per agent.

## What is native, and what is ours

| Layer | Where it lives |
|---|---|
| Capabilities (actions) | Home Assistant: `script__*`, entity actions, blueprints, `homeassistant__search_actions` |
| Tool contracts, API registry, merging | `helpers/llm.py` — `async_register_api`, `API`, `APIInstance`, `MergedAPI` |
| Enablement | the agent integration's multi-select, built from `llm.async_get_apis()` |
| **Skill sets** | config subentries — the unit a human manages and an assistant enables |
| **Skills** | stored inside the set; authored here, one per dialog |
| **The index + the reader** | one `llm.API` per set |

Verified against core 2026.12:
- `llm.async_register_api(hass, api)` accepts any API with a distinct `id` +
  `name` and returns an unregister callable → per-set APIs are trivially legal.
- `local_openai_compatible/config_flow.py` builds its API multi-select from
  `llm.async_get_apis(hass)` (`label=api.name, value=api.id`) → our sets appear
  as rows there. This is the toggle.
- Platform `llm_tools` attach to whichever core API is enabled, so they cannot
  be toggled per set. Per-set granularity requires per-set APIs.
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
- `async_show_menu` works in a subentry flow (bayesian's `async_step_user` uses
  it to choose an observation type), and an integration may expose **several
  subentry types**, each getting its own "Add …" button on the integration page
  (mta: subway + bus; geocaching: code + tracked cache). Each subentry has
  `config_entries/subentries/update` and `/delete` commands, so per-item edit and
  delete are native; the row shows the subentry title, and rows are listed per
  entry without grouping by type.

## Why the index/reader split

Descriptions are routing hints: they are in every prompt the set is enabled for,
so they are capped and short. Bodies are read on demand, so they carry the full
procedure at zero prompt cost. Bodies may contain Jinja, rendered **when read**,
never in the index — live state in a skill costs nothing until that skill is
used. (`homeassistant__render_template` already exists; the reader rendering
just saves the model a turn.)

The set bounds the prompt cost; the read bounds the body cost. That pairing is
the whole discipline, and it is why a set is the right unit to manage.

## Storage

Both kinds of row are config subentries, so they are edited in the UI, backed up
by Home Assistant, and need no SSH, no file deploy, and no second store. A
**set** holds a title and a routing description. A **skill** holds a slug derived
from its title, a description, a body, and the id of the set it belongs to —
that field is the whole of the grouping.

Skills got rows of their own because Tony asked for a management flow that did
not route through the set's reconfigure dialog, and because rows are what Home
Assistant manages natively (`config_entries/subentries/update` and `/delete`).
The cost is honest and known: the integration page lists rows without grouping
them by set, so the set's own dialog renders the rows that point at it; deleting
a set removes the skills in it (the listener drops rows whose set is gone, since
nothing can read them). Skills stored inside a set's data by the first shape are
moved into rows at setup; a set whose stored list holds anything invalid is left
untouched rather than half-migrated, so nothing is ever stored twice.

The fork we deliberately took: review is UI-only, no `git diff`, and bodies ride
in `.storage`. If bodies grow or review-by-diff matters, bodies move to a store
(SQLite, as the banks do) with metadata left in the row. Nothing in the read path
changes — `model.parse_set` is already the only reader.

## Bricks

- **B1 — entry + skill-set subentry flow.** Done. A set is a subentry; names are
  unique per entry; renaming renames the row everywhere.
- **B2 — skill CRUD.** Done twice. First as dialogs inside the set's reconfigure
  flow; then, after the first live run, as a subentry type of its own — Tony's
  choice from the two shapes I could evidence ("not the most elegant" was the
  brief). Add-skill is its own button, edit and delete are native row actions,
  and the set field stays editable so a skill can move between sets. Separate
  fields, validation naming the field that failed; a renamed skill follows its
  new slug.
- **B3 — the per-set API.** Done. Index prompt, one reader tool, render-on-read,
  registry that re-syncs on add/remove/rename. The reader reads rows through a
  provider rather than a snapshot: editing a skill or moving it between sets
  touches no set row, so a stale list would offer a skill that has moved.
- **B4 — deploy one real set through Janet.** Done on VM106 (the `homeassistant`
  VM on Britannia, pve01), 2026-12-18: a
  "Weather" set with one skill ("Weather today"), enabled on Janet. A voice turn
  ("How's the forecast looking for tomorrow?") produced
  `skills_read {skill: weather-today}` → the body rendered with live data
  (`sun.sun` = above_horizon, next setting 22:13) → she then called
  `homeassistant__GetLiveContext` naming the weather entity the skill pointed at.
  The index reached the prompt, the read happened on demand, and the render was
  real. What she did next was hers, not ours: she answered from the prior turn's
  current conditions rather than fetching tomorrow's forecast — steering, not a
  defect in the mechanism.
- **B5 — agents authoring skills, and a review surface.** Deferred until B4 shows
  what agents actually want to write.

Deliberately not built: no shell or python runtime (skills name actions, they
don't run code), no execution sandbox, no directory scanning, no per-agent
binding, no `enabled` flag on the set (the API row is the switch).

## Verification

`tests/` run against core 2026.12 in the ha-assist-memory venv — 80 tests:
model validation and slug rules, gathering rows by set and the orphan/migration
rules, index composition (bodies absent), reference resolution, render-on-read
with a real `HomeAssistant`, the reader's error paths and its live reads after an
edit or a move, registry add/remove/rename and slug collisions, the house-
keeping against a recording config-entry stand-in, the flow steps driven directly
(`test_flow_steps.py` — a subentry flow needs only `handler`, a `context`
carrying `source` and a hass whose `config_entries.async_get_known_entry`
resolves the entry), the form schemas serialized exactly as core serializes them
for the frontend, the template field accepting markdown-with-Jinja and rejecting
Jinja that cannot parse, and a strings-completeness guard for both subentry
types (every error and abort key has text, nothing unused, no angle brackets,
every placeholder is one the flow supplies, and the limits stated in the messages
are the limits the code enforces).

Fixed after live click-throughs on VM106, 2026-12-18 — two defects, both in code
no local test had reached:

1. Submitting the add-skill form raised `AttributeError: 'Skill' object has no
   attribute 'set'` at `_write_skill`: the stored dict was built by iterating the
   stored key tuple through `getattr()` on the validated skill, and the set id is
   not one of the skill's fields. The data is now written field by field.
2. A skill that was added successfully then disappeared from the page — and the
   migrated skill too. `ConfigSubentry.data` is a `MappingProxyType`, which is a
   `Mapping` but **not** a `dict`, so every `isinstance(data, dict)` read saw an
   empty row; an empty skill row looks like a skill with no set, which is what
   the startup housekeeping deletes. Rows are now read through one mapping helper
   (`model._data_of`). This also meant no set could ever offer a skill: the
   reader would have found nothing to index.

The test fixtures now hold row data as `MappingProxyType`, exactly as core does,
and edits in tests rebuild the row rather than mutate it (`conftest.replace_row`)
because core's rows are immutable. The step tests — which did not exist when
this shipped — cover the add path, each missing field naming itself, uniqueness
within a set, and an edit that moves a row. The error mapping that picks which
message a refusal shows matches the model's quoted field names exactly rather
than loose words, and a missing description has its own message instead of the
generic one.

The cost of the first live test being the only thing that caught the second
defect: Tony's original "Weather today" skill was cleared from the set's legacy
field by the migration and then deleted as a false orphan, so its text is gone
from storage. It needs re-adding (or restoring from the trace captured earlier
in this session).

Checked on VM106 (the `homeassistant` VM on Britannia, pve01), 2026-12-18: the
set's row appears in ha-local-openai's LLM
API multi-select and Janet used it; the subentry dialogs rendered and were used to
create the set and its skill; a body with Jinja rendered against real state.

Still unproven:
1. A body that cannot render (a template error at read time) reporting as a
   human-fixable message rather than poisoning the turn.
2. Renaming a set leaving the old row gone and the new one selectable.
3. Whether the template field's editor completes entity ids in a flow dialog
   (core uses the selector in other integrations' flows; our own dialog is
   unconfirmed).

`manifest.json` requires 2026.12.0 and `single_config_entry`. No runtime deps.

## Status

Deployed to Britannia and proven end to end through Janet (B1–B4). Tests pass
locally; no runtime code has been exercised on a live instance beyond that one
set. Git has no remote and nothing is pushed — Gitea is Tony's call.

Open design question, raised after the first live run: the management flow routes
through the set's reconfigure dialog (a chooser, then one form per action). Two
better shapes are available and both are used by core integrations — a menu in
place of the dropdown, or each skill as its own subentry type so add/edit/delete
are rows in the integration page. See the verified section above; the choice is
Tony's, and the second one changes storage and the registry's read path.
