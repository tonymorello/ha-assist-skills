"""Assist Skills: capability bundles (tool + skill) for Home Assistant assistants.

One config entry, one llm.API instance ("Skill Tools"). The integration is a
loader: it scans the configured skills directory (default `skills/` under the
HA config dir), and whatever valid bundles are in the folder at setup get
registered. Each bundle is a directory following the Agent Skills convention —
SKILL.md with frontmatter (name, description, procedure body) — plus an
optional tool.yaml pairing it with an executable tool (shell command or
python_script). Enabling the tool in the agent's LLM API settings enables the
skill: the index in the prompt only names bundles whose tools exist.

Malformed bundles fail loudly — the error names the file and the bundle is
skipped — never half-registered. Reloading the config entry re-scans the
folder; hot-reload on file change is not in v0.1.

Execution goes through HA's native runtime: shell commands via the
shell_command component's executor, python scripts via the python_script
service. Bundles are thin adapters (fetch, call a service, format output),
not libraries — anything needing exotic dependencies is an integration's job.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, llm

from .const import CONF_BUNDLE_DIR, DOMAIN
from .loader import load_bundles
from .llm_api import SkillsAPI

_LOGGER = logging.getLogger(__name__)

DEFAULT_BUNDLE_DIR = "skills"

CONFIG_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_BUNDLE_DIR, default=DEFAULT_BUNDLE_DIR): cv.string,
    }
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    rel_dir = str(entry.data.get(CONF_BUNDLE_DIR) or DEFAULT_BUNDLE_DIR)
    root = Path(hass.config.path(rel_dir))

    # Parsing touches the filesystem: run it off the event loop.
    bundles, errors = await hass.async_add_executor_job(load_bundles, root)

    for err in errors:
        _LOGGER.error("Assist Skills skipped a bundle: %s", err)

    if not bundles:
        _LOGGER.warning(
            "Assist Skills found no executable bundles in %s; nothing registered.",
            root,
        )

    api = SkillsAPI(hass, bundles)
    unregister: Callable[[], None] = llm.async_register_api(hass, api)
    entry.async_on_unload(unregister)

    _LOGGER.info(
        "Assist Skills registered %d tool(s) from %s: %s",
        len(bundles),
        root,
        ", ".join(b.tool_name for b in bundles) or "(none)",
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
