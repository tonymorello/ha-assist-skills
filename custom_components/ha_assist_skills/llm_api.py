"""The LLM API instance: registered skill tools + skill index prompt.

One llm.API instance ("Skill Tools"). At setup every executable bundle's tool
registers with HA's llm platform, so the agent's per-tool enable list shows
them and enabling a tool is what makes it callable. The api_prompt carries
the index of enabled skills — name, description, and where to read more —
so the know-how arrives coupled to the capability, nothing more.

Execution hands off to HA's native runtime: shell bundles run through the
shell_command component's executor (same subprocess path core uses), python
bundles execute via the python_script service when that integration is set
up on Britannia.
"""

from __future__ import annotations

import shlex
from typing import Any

from homeassistant.components.shell_command import services as shell_services
from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm

from .const import DOMAIN, MAX_DESCRIPTION_CHARS
from .loader import RUNTIME_PYTHON_SCRIPT, ToolBundle


class _SkillTool(llm.Tool):
    """One executable bundle exposed as an llm tool."""

    def __init__(self, bundle: ToolBundle) -> None:
        self._bundle = bundle

    @property
    def name(self) -> str:  # type: ignore[override]
        return self._bundle.tool_name

    @property
    def description(self) -> str:  # type: ignore[override]
        # Tool descriptions are the prompt surface: state the capability as a
        # declarative fact, and point at the skill body for procedure.
        desc = self._bundle.description[:MAX_DESCRIPTION_CHARS]
        return f"{desc}. Procedure and details: read skills/{self._bundle.slug}/SKILL.md."

    @property
    def input_schema(self) -> dict[str, Any]:  # type: ignore[override]
        return {
            name: {"type": "string", "description": text or name}
            for name, text in self._bundle.input_schema.items()
        }

    @staticmethod
    def _error(message: str) -> llm.ToolResult:
        return llm.ToolResult(error=True, data={"message": message})

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> llm.ToolResult:
        bundle = self._bundle
        args = {k: str(v) for k, v in (tool_input.tool_input or {}).items()}

        if bundle.runtime == RUNTIME_PYTHON_SCRIPT:
            if bundle.script_path is None:
                return self._error("Bundle has no script file.")
            try:
                source = bundle.script_path.read_text(encoding="utf-8")
            except OSError as err:
                return self._error(f"Cannot read script: {err}")
            try:
                await hass.services.async_call(
                    "python_script",
                    f"{DOMAIN}_{bundle.slug}",
                    args,
                    blocking=True,
                )
            except Exception as err:  # noqa: BLE001 — report to the model, not a crash
                return self._error(f"Script failed: {err}")
            return llm.ToolResult(
                data={"result": f"Ran skills/{bundle.slug} script with args {args}."}
            )

        # shell runtime: same executor core's shell_command uses.
        if bundle.command is None and bundle.script_path is None:
            return self._error("Bundle has no command or script.")
        if bundle.script_path is not None:
            try:
                base = bundle.script_path.read_text(encoding="utf-8").strip()
            except OSError as err:
                return self._error(f"Cannot read script: {err}")
        else:
            base = bundle.command.strip()  # type: ignore[union-attr]
        command = base
        if args:
            command = base + " " + " ".join(shlex.quote(v) for v in args.values())
        run = getattr(shell_services, "async_run_command", None)
        if run is None:
            return self._error(
                "shell_command executor not available; enable the shell_command integration."
            )
        try:
            code, stdout, stderr = await run(hass, command)
        except Exception as err:  # noqa: BLE001
            return self._error(f"Command failed: {err}")
        if code != 0:
            return self._error(
                f"Command exited {code}: {(stderr or stdout or '').strip()[:500]}"
            )
        return llm.ToolResult(data={"result": stdout.strip()[:4000]})


class SkillsAPI(llm.API):
    """llm.API contributing skill tools and the enabled-skill index."""

    def __init__(self, hass: HomeAssistant, bundles: list[ToolBundle]) -> None:
        super().__init__(hass)
        self._bundles = bundles

    async def async_get_api_instance(self, llm_context: llm.LLMContext | None) -> llm.APIInstance:
        tools: list[llm.Tool] = [_SkillTool(b) for b in self._bundles]
        lines = [
            "## Skills",
            "Capabilities below come from bundled skills. When a task matches a skill, "
            "follow its procedure; the tool is already enabled.",
        ]
        for b in self._bundles:
            lines.append(f'- "{b.skill.name}": {b.skill.description[:200]}')
        return llm.APIInstance(
            api_name=self.api_name(),
            api_prompt="\n".join(lines),
            tools=tools,
            # Tool selection is the agent's per-tool enable list in the LLM
            # API settings; nothing here pre-enables anything.
        )

    def api_name(self) -> str:
        return "Skill Tools"

    def api_config(self) -> dict[str, Any]:
        return {"integration": DOMAIN}
