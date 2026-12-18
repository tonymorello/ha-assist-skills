"""Bundle loader: read capability bundles from the skills directory.

A bundle is a directory containing SKILL.md (Agent Skills convention: YAML
frontmatter with name/description, markdown body). A bundle that also ships
tool.yaml gains an executable tool half: schema + runtime + command/script.
Whatever is in the folder at setup gets loaded; a malformed bundle fails
loudly, naming the file, and is skipped — it never half-registers.

Parsing runs in an executor job: nothing here touches the event loop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .const import (
    CONF_COMMAND,
    CONF_DESCRIPTION,
    CONF_INPUT_SCHEMA,
    CONF_NAME,
    CONF_RUNTIME,
    CONF_SCRIPT,
    MAX_DESCRIPTION_CHARS,
)

RUNTIME_SHELL = "shell"
RUNTIME_PYTHON_SCRIPT = "python_script"
VALID_RUNTIMES = (RUNTIME_SHELL, RUNTIME_PYTHON_SCRIPT)


class BundleError(Exception):
    """A bundle is malformed. The message names the offending file."""


@dataclass
class SkillFrontmatter:
    name: str
    description: str
    body: str


@dataclass
class ToolBundle:
    slug: str
    skill: SkillFrontmatter
    tool_name: str
    description: str
    input_schema: dict[str, str] = field(default_factory=dict)
    runtime: str = RUNTIME_SHELL
    command: str | None = None
    script_path: Path | None = None


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split SKILL.md into (frontmatter dict, body). Raises BundleError."""
    if not text.startswith("---"):
        raise BundleError("SKILL.md must start with a '---' frontmatter block")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise BundleError("SKILL.md frontmatter block is not closed")
    try:
        meta = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError as err:
        raise BundleError(f"SKILL.md frontmatter is not valid YAML: {err}") from err
    if not isinstance(meta, dict):
        raise BundleError("SKILL.md frontmatter must be a mapping")
    return meta, parts[2].strip()


def _parse_skill(path: Path) -> SkillFrontmatter:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise BundleError(f"cannot read {path}: {err}") from err
    meta, body = parse_frontmatter(text)
    name = str(meta.get("name") or "").strip()
    description = str(meta.get("description") or "").strip()
    if not name:
        raise BundleError(f"{path}: frontmatter needs a 'name'")
    if not description:
        raise BundleError(f"{path}: frontmatter needs a 'description'")
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise BundleError(
            f"{path}: description exceeds {MAX_DESCRIPTION_CHARS} characters"
        )
    return SkillFrontmatter(name=name, description=description, body=body)


def _parse_input_schema(raw: object, where: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise BundleError(f"{where}: input schema must be a mapping of name -> description")
    out: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip():
            raise BundleError(f"{where}: parameter names must be non-empty strings")
        out[key.strip()] = "" if value is None else str(value)
    return out


def _parse_tool(path: Path, skill: SkillFrontmatter, slug: str) -> ToolBundle:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise BundleError(f"cannot read {path}: {err}") from err
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as err:
        raise BundleError(f"{path} is not valid YAML: {err}") from err
    if not isinstance(data, dict):
        raise BundleError(f"{path} must be a mapping")

    runtime = str(data.get(CONF_RUNTIME) or RUNTIME_SHELL).strip()
    if runtime not in VALID_RUNTIMES:
        raise BundleError(
            f"{path}: runtime must be one of {VALID_RUNTIMES}, got '{runtime}'"
        )

    command = data.get(CONF_COMMAND)
    script = data.get(CONF_SCRIPT)
    if runtime == RUNTIME_SHELL:
        if not command and not script:
            raise BundleError(f"{path}: shell runtime needs 'command' or 'script'")
        if script and not isinstance(script, str):
            raise BundleError(f"{path}: 'script' must be a file name")
        script_path = None
        if script:
            # Reject traversal escapes (..), but allow subpaths like scripts/x.sh.
            escaped = ".." in Path(script).parts
            candidate = path.parent / script
            if escaped or not candidate.is_file():
                raise BundleError(
                    f"{path}: script file '{script}' does not exist in the bundle"
                )
            script_path = candidate
        elif command is not None and not isinstance(command, str):
            raise BundleError(f"{path}: 'command' must be a string")
    else:
        if not script or not isinstance(script, str):
            raise BundleError(
                f"{path}: python_script runtime needs a 'script' file name"
            )
        # python_script loads scripts from the top level of its script dir;
        # keep the bundle-local path for reading, the bare name for the service.
        if Path(script).name != script or not (script_path := path.parent / script).is_file():
            raise BundleError(f"{path}: script file '{script}' does not exist in the bundle")

    tool_name = str(data.get(CONF_NAME) or slug).strip()
    description = str(data.get(CONF_DESCRIPTION) or skill.description).strip()

    return ToolBundle(
        slug=slug,
        skill=skill,
        tool_name=tool_name,
        description=description,
        input_schema=_parse_input_schema(data.get(CONF_INPUT_SCHEMA), path),
        runtime=runtime,
        command=str(command) if command else None,
        script_path=script_path,
    )


def load_bundles(root: Path) -> tuple[list[ToolBundle], list[str]]:
    """Load every bundle under `root`. Returns (bundles, errors).

    Each error is a human-readable string naming the skipped bundle; loading
    continues past it. Bundles without tool.yaml are knowledge-only: their
    SKILL.md is validated but no tool registers in v0.1.
    """
    bundles: list[ToolBundle] = []
    errors: list[str] = []
    if not root.is_dir():
        return bundles, errors

    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        skill_md = entry / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"{entry}: directory has no SKILL.md, skipped")
            continue
        try:
            skill = _parse_skill(skill_md)
        except BundleError as err:
            errors.append(str(err))
            continue

        tool_yaml = entry / "tool.yaml"
        if not tool_yaml.is_file():
            # Knowledge-only bundle: validated, not registered (v0.1).
            continue
        try:
            bundles.append(_parse_tool(tool_yaml, skill, entry.name))
        except BundleError as err:
            errors.append(str(err))

    # Tool names must be unique across the folder — a collision would make
    # one bundle silently shadow another.
    seen: dict[str, str] = {}
    for b in bundles:
        if b.tool_name in seen:
            errors.append(
                f"{b.slug}: tool name '{b.tool_name}' already used by '{seen[b.tool_name]}'"
            )
        else:
            seen[b.tool_name] = b.slug
    bundles = [b for b in bundles if seen.get(b.tool_name) == b.slug]

    return bundles, errors
