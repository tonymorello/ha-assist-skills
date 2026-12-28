# Assist Skills for Home Assistant

[![Add this integration via HACS in your Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=tonymorello&repository=ha-assist-skills&category=integration)
[![Configure this integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ha_assist_skills)

Procedural knowledge for Home Assistant conversation assistants: **skill sets**,
each a group of procedures an assistant can be given. A skill is a name, a
short description the assistant routes on, and a procedure it reads when a task
matches.

A skill names capabilities Home Assistant already exposes — `weather.get_forecasts`,
`script.morning_report`, `homeassistant__search_actions` — and Home Assistant
performs them. What the skill adds is the know-how: the order to do things in,
where the answers actually come from here.

An assistant cannot always reach an action: the read-only API a voice assistant
typically has performs nothing. For that case a skill can **grant an action**. You
pick it from Home Assistant's own action picker and nothing else is typed: the tool
the assistant is offered is built from what Home Assistant already documents about
that action — its fields, the selectors it declares, what it can act on, whether it
answers. It keeps the action's own name (`weather.get_forecasts` is offered as
`weather__get_forecasts`), so the procedure and the tool list agree. Nothing else
gains it.

What the registry does not supply is only the prose: most actions carry no
description, so the tool's description is assembled mechanically from the action's
own schema — what it calls, which fields it needs, which values a field offers.
*When* to reach for it is never guessed: that is the skill's procedure. A capability
that needs several steps together is a script: Home Assistant already turns an exposed
script into a tool.

### Naming

Two shapes, deliberately unlike each other. A skill's identifier is kebab-case,
derived from its name by Home Assistant's own slugify — `Weather Forecast Ops` becomes
`weather-forecast-ops` — and it follows a rename through the edit dialog, so the
identifier the index prints is always the current one. A granted
action keeps the action's name with core's separator — `weather.get_forecasts` is
offered as `weather__get_forecasts`. Hyphens mean a procedure you read; underscores
mean an action you call. In the prompt a grant is listed under the skill that grants
it, so the name and the procedure that says when to use it arrive as one entry.

## How it works

1. Add the integration once per skill set, and name it ("Kitchen help",
   "Weather"). The name is what an assistant is offered, so a second, unrelated
   set of procedures is a second entry of this integration.
2. On its page, use **"Add skill"**. One screen writes it: a name, when to use
   it, the procedure — and a collapsed **Expose tools** box
   where you pick from Home Assistant's own action registry (optional — most
   skills need none). Each pick is offered as a tool named after the action
   (`weather.get_forecasts` → `weather__get_forecasts`), and the row carries
   that name the moment the action is chosen — a small frontend extension ships
   with the integration for exactly this; the save repeats and validates it.
   That spelling is what the procedure must use. The tools a skill declares
   are offered to every assistant enabled on this skill set, from the moment
   the set is enabled.
   A row's menu can **Rename** it — the tool is then offered under that name,
   and the procedure must use it (names are lowercase; a mixed-case name is
   corrected on save) — and **Add note** adds to what the assistant
   reads about the tool. A name you set by hand is never overwritten. Each
   skill is a row with Home Assistant's native edit and delete — and a
   **Move** item that carries it to another skill set, refusing a name the
   other set already uses. With no other set yet, it opens the add panel and
   moves the skill when you save.
3. Enable the skill set **in the assistant's own LLM API settings**, as
   "Skills: Kitchen". Unchecked, nothing from it reaches that assistant.

Only the index — each skill's name, description, and the actions that skill grants —
is in every prompt. A procedure is read
when the assistant decides the skill applies, and is rendered then, so a procedure
may contain Jinja templates over live state at no prompt cost. The procedure is
edited with Home Assistant's template editor, which completes entity ids and
checks the Jinja as you type.

Grants are checked when you save, against the actions Home Assistant actually has.
What you filled in while picking is kept, and it is decided: a field or a target you
filled in is no longer something the assistant can supply, and the action is called
with your value. A field you left blank stays the assistant's, filled from what the
action itself documents. A capability that needs several steps together belongs in a
script. Two skills may declare one action identically — same action, same pinned
parameters — which shares the tool rather than claiming the name twice; a name
claimed with a different tool is refused at save, naming the row that owns it.
A skill grants at most 8 actions, because every grant is a tool in
every prompt the skill set is enabled for.

Tools are built when the assistant is asked, not when you save: editing a skill
changes what is offered on the next prompt with no restart, and an action that
stops existing simply stops being offered. What an assistant can already reach is
untouched — a grant adds the one action it names.

## Requirements

Home Assistant 2026.12 or newer. No runtime dependencies.

## Layout

```
custom_components/ha_assist_skills/   the integration
  model.py       the stored shape, validation, the index, rendering
  config_flow.py the skill set entry, and the skill row
  llm_api.py     one API per entry: the index prompt and the skill reader
  tools.py       a granted action, as a tool built from Home Assistant's registry
  services.py    moving a skill between sets
  web/           two small frontend extensions: grant naming, the set page
DESIGN.md        the blueprint, and what was verified against core
tests/           runs against core 2026.12
```

## Status

Deployed on Home Assistant 2026.12 and proven end to end through a voice
assistant: the index reached the prompt, a skill was read on demand, its Jinja
rendered against live state, and a granted action was called in a live turn —
`weather__get_forecasts` answered from the entity the author pinned, with the
model supplying only the field it chose. See `DESIGN.md` for the design, what
has been verified against core, and what is still unproven.
