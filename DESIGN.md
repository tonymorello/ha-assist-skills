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
  dedicated frontend. The authoring form is separate fields with a
  `TextSelector(multiline=True)` body.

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

Simple for now: skills live in the subentry's data, so they are edited in the
UI, backed up by Home Assistant, and need no SSH, no file deploy, and no second
store. The slug is derived from the name with core's own slugify, so the
identifier always follows what the assistant was shown.

The fork we deliberately took: review is UI-only, no `git diff`, and bodies ride
in `.storage`. If bodies grow or review-by-diff matters, bodies move to a store
(SQLite, as the banks do) with metadata left in the subentry. Nothing in the
read path changes — `model.parse_set` is already the only reader.

## Bricks

- **B1 — entry + skill-set subentry flow.** Done. A set is a subentry; names are
  unique per entry; renaming renames the row everywhere.
- **B2 — skill CRUD inside a set.** Done. Add / edit / delete one skill per
  dialog, separate fields, validation naming the field that failed; a renamed
  skill follows its new slug.
- **B3 — the per-set API.** Done. Index prompt, one reader tool, render-on-read,
  registry that re-syncs on add/remove/rename and does nothing on content edits.
- **B4 — deploy one real set through Janet.** Pending: one set pointing at native
  scripts and entities, enabled on Janet, and proven end to end.
- **B5 — agents authoring skills, and a review surface.** Deferred until B4 shows
  what agents actually want to write.

Deliberately not built: no shell or python runtime (skills name actions, they
don't run code), no execution sandbox, no directory scanning, no per-agent
binding, no `enabled` flag on the set (the API row is the switch).

## Verification

`tests/` run against core 2026.12 in the ha-assist-memory venv — 40 tests:
model validation and slug rules, loud-per-skill parsing, index composition (bodies
absent), reference resolution, render-on-read with a real `HomeAssistant`, the
reader's error paths, registry add/remove/rename and slug collisions, and the
form schemas serialized exactly as core serializes them for the frontend.

What only Britannia can prove, to be checked at B4:
1. "Skills: <set>" rows appear in ha-local-openai's LLM API multi-select, and an
   unchecked set contributes nothing.
2. The subentry dialogs render and behave (the codec test proves serializability,
   not the UI).
3. Jinja in a body renders against real entities, and a broken body reports as a
   human-fixable error rather than poisoning the turn.
4. Renaming a set leaves the old row gone and the new one selectable.

`manifest.json` requires 2026.12.0 and `single_config_entry`. No runtime deps.

## Status

Built locally (B1–B3), tested locally, not deployed. Git initialized with the
superseded v0.1 scaffold as its first commit; no remote and no push yet —
Gitea is Tony's call.
