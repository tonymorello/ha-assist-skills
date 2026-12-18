"""Constants for Assist Skills."""

from __future__ import annotations

DOMAIN = "ha_assist_skills"

# Two subentry types, both first-class in the integration page:
#   skill_set — the unit an assistant enables (one LLM API per set, so the set
#              is its own row in an assistant's LLM API settings), and the only
#              thing a checkbox can turn on or off;
#   skill     — one procedure, its own row with native edit and delete. It
#              belongs to a set through CONF_SET; ungrouped rows are the price
#              of native management, and the set's dialog lists its skills.
SUBENTRY_TYPE_SET = "skill_set"
SUBENTRY_TYPE_SKILL = "skill"

# Set data
CONF_DESCRIPTION = "description"  # routing hint, shown wherever the set is named
CONF_SKILLS = "skills"  # legacy: skills were stored here before they had rows

# Skill data
CONF_SET = "set"  # subentry_id of the set this skill belongs to
CONF_NAME = "name"  # display name; the slug is derived from it
CONF_SLUG = "slug"  # identifier the assistant calls the skill by
CONF_BODY = "body"  # markdown procedure; may contain Jinja

# Descriptions are routing hints: they are paid for on every prompt the set is
# enabled for, so they stay short. The body is read on demand, so it carries
# the procedure in full and is capped only to keep a paste from wedging the
# config entry.
MAX_SET_DESCRIPTION = 200
MAX_SKILL_DESCRIPTION = 200
MAX_SKILL_BODY = 20000

# Names become rows in the integration page and lines in an assistant's prompt.
# A long name is a description in the wrong field.
MAX_SET_NAME = 64
MAX_SKILL_NAME = 64

# Slugs are what the assistant passes back; a runaway name should not become a
# runaway identifier.
MAX_SKILL_SLUG = 64
