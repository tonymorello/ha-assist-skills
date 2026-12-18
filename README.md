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

1. Add the integration once.
2. On its page, use **"Add skill set"** to name a set and say what it covers.
   A set is the unit an assistant is given.
3. Use **"Add skill"** to write procedures: choose the set, give a name, say when
   to use it, and write the procedure. Each skill is a row of its own with Home
   Assistant's native edit and delete; moving one to another set is an edit of
   its set field. Deleting a set removes the skills in it.
4. Enable a set **in the assistant's own LLM API settings**, as
   "Skills: Kitchen". Unchecked, nothing from it reaches that assistant.

Only the set's index — names and descriptions — is in every prompt. A procedure
is read when the assistant decides the skill applies, and is rendered then, so a
procedure may contain Jinja templates over live state at no prompt cost. The
procedure is edited with Home Assistant's template editor, which completes entity
ids and checks the Jinja as you type.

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

Deployed on Home Assistant 2026.12 and proven end to end through a voice
assistant: the index reached the prompt, a skill was read on demand, and its
Jinja rendered against live state. See `DESIGN.md` for the design, what has been
verified against core, and what still needs a live click-through.
