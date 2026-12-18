# ha-assist-skills

Procedural knowledge for Home Assistant conversation assistants: **skill sets**,
each a group of procedures an assistant can be given. A skill is a name, a short
description the assistant routes on, and a procedure it reads when a task
matches.

This integration runs nothing. Skills name capabilities Home Assistant already
exposes — `script__weather_forecast`, a weather entity,
`homeassistant__search_actions` — and Home Assistant performs them. What the
skill adds is the know-how: the order to do things in, where the answers
actually come from here.

## How it works

1. Add the integration once, then add skill sets from its page.
2. Add skills inside a set: a name, when to use it, and the procedure.
3. Enable a set **in the assistant's own LLM API settings**, as
   "Skills: &lt;set&gt;". Unchecked, nothing from it reaches that assistant.

Only the set's index — names and descriptions — is in every prompt. A procedure
is read when the assistant decides the skill applies, and is rendered then, so a
procedure may contain Jinja templates over live state at no prompt cost.

## Requirements

Home Assistant 2026.12 or newer. No runtime dependencies.

## Layout

```
custom_components/ha_assist_skills/   the integration
  model.py       the stored shape, validation, the index, rendering
  config_flow.py the integration entry, then skill sets and skills
  llm_api.py     one API per set: the index prompt and the skill reader
DESIGN.md        the blueprint, and what was verified against core
tests/           runs against core 2026.12
```

## Status

Built and tested locally; not deployed. See `DESIGN.md` for the design, what has
been verified against Home Assistant 2026.12, and what still needs a live
instance.
