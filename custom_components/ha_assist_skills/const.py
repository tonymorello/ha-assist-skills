"""Constants for Assist Skills."""

from __future__ import annotations

DOMAIN = "ha_assist_skills"

# Config entry keys
CONF_BUNDLE_DIR = "bundle_dir"  # relative to HA config dir, default "skills"

# Bundle directory layout (Agent Skills convention):
#   <dir>/<slug>/SKILL.md   — frontmatter (name, description) + body; the skill half.
#   <dir>/<slug>/tool.yaml  — optional tool half: schema + runtime + command.
# A bundle without tool.yaml is knowledge-only and never registers a tool.

# Bundle file keys (tool.yaml)
CONF_NAME = "name"            # tool name, defaults to the directory slug
CONF_DESCRIPTION = "description"  # defaults to SKILL.md frontmatter description
CONF_INPUT_SCHEMA = "input_schema"  # dict: JSON-schema-like parameter definitions
CONF_RUNTIME = "runtime"      # "shell" | "python_script"
CONF_COMMAND = "command"      # shell: inline command template (args appended)
CONF_SCRIPT = "script"        # shell: script file in the bundle, OR python_script
#                             #   file name passed to the python_script service

MAX_DESCRIPTION_CHARS = 1024
DEFAULT_TIMEOUT_SECONDS = 30
