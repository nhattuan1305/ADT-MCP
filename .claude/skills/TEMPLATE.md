# Skill template (one per MCP tool)

Copy the block below to
`.claude/skills/sap-adt-<tool-name-with-hyphens>/SKILL.md` and fill it in.
This file sits loose in `.claude/skills/`, not in a folder of its own, so
Claude Code does not load it as a skill. The structure follows Anthropic Agent Skills: YAML
frontmatter with `name` + `description`, then a short Markdown body. The
frontmatter is always in the agent's context; the body is read only when the
skill triggers, so keep the body short and put long material in
`references/` next to `SKILL.md`.

Rules:

- `name` = the folder name: `sap-adt-` + the tool name with `_` → `-`
  (`get_source` → `sap-adt-get-source`). Lowercase, digits, hyphens, ≤ 64 chars.
- `description` (≤ 1024 chars, one line): what the tool does, then
  `Use when …` with the situations and phrasings that should trigger it,
  then `instead of …` hints when a neighbouring tool fits better. Name the
  tool exactly (`get_source`) and the server (`sap-adt` MCP).
- English, imperative, explain *why* a rule matters instead of shouting.
- Generic only: no real system names, tenant hosts, user ids, packages,
  transports or customer object names. Use the placeholders below.
- Keep it in sync with the tool's docstring and signature in
  `src/adt_mcp/server.py`.

Placeholders:

| Kind | Use |
| --- | --- |
| system | `DEV-100` |
| package | `ZDEMO` |
| transport | `DEVK900123` |
| dialog user / communication user | `CB0000000001` / `CC0000000001` |
| tenant host | `my000000.s4hana.cloud.sap` |
| own objects | `ZCL_DEMO`, `ZI_DEMO`, `ZBP_I_DEMO`, `ZSD_DEMO`, `ZSB_DEMO` |

Standard SAP objects (`I_COUNTRY`, `MARA`, `IF_OO_ADT_CLASSRUN`) are fine.

````markdown
---
name: sap-adt-<tool-name>
description: <What it does, one sentence>. Use when <situations / user phrasings>. Prefer <other tool> when <case>. Tool `<tool_name>` of the sap-adt MCP server.
---

# <tool_name>

<One or two sentences: what it returns or changes.>

**Access:** read-only | writes to SAP (needs `allow_write`, package in
`write_packages`; ask the user first) | needs `allow_debug` · **core:** yes/no

## When to use

- <situation>

## When not to use

- <situation> → use `<other_tool>`.

## Call

```
<tool_name>(system, <required>, <optional>=<default>)
```

- `<param>`: <meaning, allowed values, why it matters>.

## Example

```
<tool_name>("DEV-100", ...)
  <shortened, anonymised output>
```

## Gotchas

- <behaviour that surprises: limits, timeouts, SAP quirks>.

## Related

`<tool_a>` (before), `<tool_b>` (after).
````
