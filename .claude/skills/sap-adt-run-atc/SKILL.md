---
name: sap-adt-run-atc
description: Run ATC (ABAP Test Cockpit) checks on one object, a list of objects or a package and return findings by priority with object, line, check and message. Use before a transport, for code review, ABAP Cloud readiness or quality checks, or when the user asks about ATC findings, check variants or warnings beyond syntax. Tool `run_atc` of the sap-adt MCP server.
---

# run_atc

Starts an ATC run and returns the findings, highest priority first.

**Access:** read-only (SAP only stores the run result; code is not changed)
· **core:** no

## When to use

- Final quality gate before release: `syntax_check` → `run_unit_tests` →
  `run_atc`.
- Check a set of changed objects (`objects=[…]`) or a small package.

## When not to use

- Plain compile errors → `syntax_check` (faster).

## Call

```
run_atc(system, object_type=None, name=None, objects=None, package="",
        variant="", max_findings=100, timeout=300, function_group=None)
```

- Pass one scope: `object_type` + `name`, `objects=[…]` (max 50, `"DDLS ZI_A"`
  or `{"type":…, "name":…}`), or `package=`.
- `variant`: empty = the system's check variant (ABAP Cloud:
  `ABAP_CLOUD_DEVELOPMENT_DEFAULT`).
- `timeout`: seconds.

## Example

```
run_atc("DEV-100", package="ZDEMO")
  ATC ABAP_CLOUD_DEVELOPMENT_DEFAULT: 6 finding(s) (priority 1,2,3 = 0,3,3)
  P2 BDEF ZI_DEMO:1  Extended Program Check (SLIN): Syntax check warning. …
```

## Gotchas

- A large package can run past `timeout`. Measured on a test tenant: a small
  package took 19 s, a large one exceeded 300 s. Pass `objects` or raise
  `timeout`.
- Line numbers are per include, as in `syntax_check`.

## Related

`syntax_check`, `run_unit_tests`, `get_object_info` (no inactive objects
left before transport).
