"""Constants for Assist Skills."""

from __future__ import annotations

DOMAIN = "ha_assist_skills"

# One subentry type: a skill, its own row with native add, edit and delete.
#
# There is deliberately no grouping layer. A config entry *is* the group: it is
# the unit Home Assistant configures, disables and lists, and it is what gets one
# LLM API, so "which skills does this assistant see" is answered where tools are
# enabled. Two bundles means two entries — the same primitive used for five
# LiteLLM connections here. An earlier shape had a `skill_set` subentry type,
# which reimplemented the config entry at a cost in fields, migrations and ids.
SUBENTRY_TYPE_SKILL = "skill"

# Entry data
CONF_API_ID = "api_id"  # stable LLM API id, written once at first setup

# Skill data. The row title is the display name: storing it again here is how
# the two would drift apart, so `name` is never a field.
CONF_SLUG = "slug"  # identifier the assistant calls the skill by
CONF_DESCRIPTION = "description"  # routing hint, in every prompt the API is on for
CONF_BODY = "body"  # markdown procedure; may contain Jinja

# Optional: capabilities a skill grants itself. A tool is a Home Assistant
# action the author named, with its fields written out, so the assistant can be
# given one thing to call instead of the whole action registry. Declaring one is
# how a skill reaches data that only an action returns — a weather forecast is
# not in any entity's attributes.
# A skill grants actions, and nothing else: each one becomes a tool built from
# the action's own description in Home Assistant's registry (see tools.py). This
# is how a skill reaches data only an action returns — a weather forecast is not
# in any entity's attributes — without any of it being authored here.
CONF_ACTIONS = "actions"  # a list of 'domain.action' ids

# A granted action is a tool in every prompt the bundle is enabled for, so a
# skill's capabilities stay few.
MAX_ACTIONS_PER_SKILL = 8

# A tool name is the row's Rename text, kept for the provider's charset: the
# OpenAI-compatible call grammar accepts [a-zA-Z0-9_-] up to 64 characters.
# Anything else is refused at save rather than silently slugged, because a
# procedure must name the exact name the tool is offered under.
MAX_TOOL_NAME = 64

# A row's Add note is what the assistant reads about the tool, so it belongs in
# the prompt: capped so one note cannot crowd the tool list out of it.
MAX_TOOL_NOTE = 1024

# Legacy keys, read only to move an old entry into this shape.
CONF_TOOLS_LEGACY = "tools"  # 0.4.0 authored declarations; a grant is an id now
CONF_SET = "set"  # skill rows pointed at a set subentry
CONF_NAME = "name"  # a row whose name was stored beside its title
CONF_SKILLS = "skills"  # skills were stored inside a set's data
SUBENTRY_TYPE_SET_LEGACY = "skill_set"

# Descriptions are routing hints: they are paid for on every prompt the API is
# enabled for, so they stay short. The body is read on demand, so it carries the
# procedure in full and is capped only to keep a paste from wedging the row.
MAX_SKILL_DESCRIPTION = 200
MAX_SKILL_BODY = 20000

# Names become rows in the integration page and lines in an assistant's prompt.
# A long name is a description in the wrong field.
MAX_SKILL_NAME = 64

# Slugs are what the assistant passes back; a runaway name should not become a
# runaway identifier.
MAX_SKILL_SLUG = 64
