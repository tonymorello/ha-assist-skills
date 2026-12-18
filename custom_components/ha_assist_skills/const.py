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
CONF_TOOLS = "tools"  # a list, each entry {name, description, action, data, read_only}
CONF_TOOL_NAME = "name"  # display name; the identifier is its slug, as with skills
CONF_TOOL_DESCRIPTION = "description"  # what the assistant is told the tool does
CONF_TOOL_ACTION = "action"  # 'domain.action', validated against the action registry
CONF_TOOL_DATA = "data"  # the fields of the action, including entity_id
CONF_TOOL_READ_ONLY = "read_only"
CONF_TOOL_PARAMETERS = "parameters"  # the author's statement; core defaults to unsafe

# Tools are in every prompt the bundle is enabled for — one schema each, so a
# bundle's capabilities stay few.
MAX_TOOLS_PER_SKILL = 8
# A parameter is in every prompt the bundle is enabled for, so a tool may carry
# few of them and each description stays short.
MAX_PARAMS_PER_TOOL = 6
MAX_PARAM_NAME = 40
MAX_PARAM_DESCRIPTION = 200
MAX_TOOL_NAME = 64
MAX_TOOL_DESCRIPTION = 200

# Core only rewrites a tool name when two APIs collide (`helpers/llm.py`), so a
# tool shipped without a prefix would go out bare and could shadow another
# integration's. We namespace ourselves, the way core's own tools do.
TOOL_NAME_PREFIX = f"{DOMAIN}__"

# Legacy keys, read only to move an old entry into this shape.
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
