# ha-assist-skills

Procedural knowledge for Home Assistant conversation assistants: **bundles of
skills**, each a group of procedures an assistant can be given. A skill is a
name, a short description the assistant routes on, and a procedure it reads when
a task matches.

This integration runs nothing. Skills name capabilities Home Assistant already
exposes — `script__weather_forecast`, a weather entity,
`homeassistant__search_actions` — and Home Assistant performs them. What the
skill adds is the know-how: the order to do things in, where the answers
actually come from here.

## How it works

1. Add the integration once per bundle, and name the bundle ("Kitchen help",
   "Weather"). The name is what an assistant is offered, so a second, unrelated
   set of procedures is a second entry of this integration.
2. On its page, use **"Add skill"** to write procedures: a name, when to use it,
   and the procedure. Each skill is a row with Home Assistant's native edit and
   delete.
3. Enable the bundle **in the assistant's own LLM API settings**, as
   "Skills: Kitchen". Unchecked, nothing from it reaches that assistant.

Only the index — names and descriptions — is in every prompt. A procedure is read
when the assistant decides the skill applies, and is rendered then, so a procedure
may contain Jinja templates over live state at no prompt cost. The procedure is
edited with Home Assistant's template editor, which completes entity ids and
checks the Jinja as you type.

## Requirements

Home Assistant 2026.12 or newer. No runtime dependencies.

## Layout

```
custom_components/ha_assist_skills/   the integration
  model.py       the stored shape, validation, the index, rendering
  config_flow.py the bundle entry, and the skill row
  llm_api.py     one API per entry: the index prompt and the skill reader
DESIGN.md        the blueprint, and what was verified against core
tests/           runs against core 2026.12
```

## Status

Deployed on Home Assistant 2026.12 and proven end to end through a voice
assistant: the index reached the prompt, a skill was read on demand, and its
Jinja rendered against live state. See `DESIGN.md` for the design, what has been
verified against core, and what still needs a live click-through.
