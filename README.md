# ha-assist-skills

Procedural knowledge for Home Assistant conversation assistants: **bundles of
skills**, each a group of procedures an assistant can be given. A skill is a
name, a short description the assistant routes on, and a procedure it reads when
a task matches.

A skill names capabilities Home Assistant already exposes — `weather.get_forecasts`,
`script.morning_report`, `homeassistant__search_actions` — and Home Assistant
performs them. What the skill adds is the know-how: the order to do things in,
where the answers actually come from here.

An assistant cannot always reach an action: the read-only API a voice assistant
typically has performs nothing. For that case a skill can **declare a capability**
— one action, the fields you pin, and the fields the assistant may supply — and it
is offered exactly that one thing, prefixed `ha_assist_skills__`. Nothing else
gains it. A capability that needs several steps together is a script: Home Assistant
already turns an exposed script into a tool.

## How it works

1. Add the integration once per bundle, and name the bundle ("Kitchen help",
   "Weather"). The name is what an assistant is offered, so a second, unrelated
   set of procedures is a second entry of this integration.
2. On its page, use **"Add skill"** to write procedures: a name, when to use it,
   the procedure. The next step is optional: pick an action from the list Home
   Assistant knows and a declaration is drafted for you to edit. Each skill is a
   row with Home Assistant's native edit and delete.
3. Enable the bundle **in the assistant's own LLM API settings**, as
   "Skills: Kitchen". Unchecked, nothing from it reaches that assistant.

Only the index — names and descriptions — is in every prompt. A procedure is read
when the assistant decides the skill applies, and is rendered then, so a procedure
may contain Jinja templates over live state at no prompt cost. The procedure is
edited with Home Assistant's template editor, which completes entity ids and
checks the Jinja as you type.

Declared actions are checked when you save, against the actions Home Assistant
actually has — including every parameter, which must be a field of the action it
belongs to. Pin a field under `data` when the answer should never vary; put it in
`parameters` when the assistant should decide. Values under `data` are rendered as
Jinja when the tool is called, so an entity can be chosen from live state. One name
may be declared by only one skill in a bundle — the second refers to it in its
procedure.

## Requirements

Home Assistant 2026.12 or newer. No runtime dependencies.

## Layout

```
custom_components/ha_assist_skills/   the integration
  model.py       the stored shape, validation, the index, rendering
  config_flow.py the bundle entry, and the skill row
  llm_api.py     one API per entry: the index prompt and the skill reader
  tools.py       a declared capability, as a tool that calls that one action
DESIGN.md        the blueprint, and what was verified against core
tests/           runs against core 2026.12
```

## Status

Deployed on Home Assistant 2026.12 and proven end to end through a voice
assistant: the index reached the prompt, a skill was read on demand, and its
Jinja rendered against live state. See `DESIGN.md` for the design, what has been
verified against core, and what still needs a live click-through.
