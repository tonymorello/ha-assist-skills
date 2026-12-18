# ha-assist-skills (scaffold — v0.1, not yet deployed)

Capability bundles for Home Assistant assistants: a folder of skills where each
skill is a directory containing its know-how (SKILL.md, Agent Skills convention)
and optionally an executable tool (tool.yaml + script). The integration is a
loader — whatever valid bundles are in the folder at setup get registered as
tools through HA's llm platform, and the prompt index names only those enabled.

## Layout

```
custom_components/ha_assist_skills/   # the loader integration
examples/weather/                     # reference bundle: SKILL.md + tool.yaml + scripts/forecast.sh
tests/test_loader.py                  # bundle parsing/validation (9 tests, green)
```

## Bundle format

`<skills-dir>/<slug>/SKILL.md` — frontmatter `name`, `description`; body = procedure.
`tool.yaml` (optional) — `name`, `description`, `runtime: shell|python_script`,
`command` or `script`, `input_schema: {param: description}`.

Validation fails loudly per file; a bad bundle is skipped and logged, never
half-registered. Duplicate tool names across the folder are rejected.

## Open items before deploy

- `shell_services.async_run_command` is probed via getattr — verify against the
  live core on Britannia (2026.12.1); fallback path exists if absent.
- python_script runtime: scripts run through HA's python_script service; sandbox
  limits apply by design (thin adapters only). Service registration shape for
  per-bundle scripts is still stubbed.
- Config flow + strings.json are minimal confirm-only; translations not built.
- No hot-reload in v0.1 (entry reload re-scans). Knowledge-only bundles
  (SKILL.md without tool.yaml) validate but don't inject yet — decide whether
  v0.2 injects their bodies into the prompt.

Design rationale: see conversation of 2026-12-17; spec draft pending in Tony's
vault. Git init + Gitea push awaiting Tony's go.
