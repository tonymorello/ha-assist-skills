"""Constants for Assist Skills."""

from __future__ import annotations

DOMAIN = "ha_assist_skills"

# A skill set is the unit a human manages and an assistant enables: one
# subentry per set, and one LLM API per set, so the set appears as its own
# row in an assistant's LLM API settings. Unchecked, neither the index nor
# the reader reaches that assistant's prompt.
SUBENTRY_TYPE_SET = "skill_set"

# Set data
CONF_DESCRIPTION = "description"  # routing hint, shown wherever the set is named
CONF_SKILLS = "skills"  # list of skill mappings

# Skill data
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

# Slugs are what the assistant passes back; a runaway name should not become a
# runaway identifier.
MAX_SKILL_SLUG = 64
