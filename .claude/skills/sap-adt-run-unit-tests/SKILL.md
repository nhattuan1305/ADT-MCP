---
name: sap-adt-run-unit-tests
description: Run ABAP Unit tests of a class, program or function group and report pass/fail per test method with assertion messages; for a class, run only some test classes or methods by name, * ? pattern or comma list. Use after changing code, before a transport, when the user asks to run or verify tests, or to reproduce a failing test. Tool `run_unit_tests` of the sap-adt MCP server.
---

# run_unit_tests

Runs ABAP Unit on SAP and returns the result per test method, with the
assertion alerts of failures.

**Access:** read-only (runs test code; no data written by the tool) ·
**core:** yes

## When to use

- After `update_source` / `update_class_include` / `activate`.
- Before a transport, together with `syntax_check` and `run_atc`.
- Rerun only the failing tests with `test_class` / `method`.

## When not to use

- Compile errors → `syntax_check`.
- A whole case folder with tests → `push_local(mode="deploy")` runs them.

## Call

```
run_unit_tests(system, object_type, name, test_class=None, method=None, timeout=300)
```

- `object_type`: CLAS, PROG or FUGR (FUGR = the whole group).
- `test_class`, `method` (CLAS only): exact names, `*` `?` patterns, or
  comma lists.
- `timeout`: seconds, default 300, range 10–3600.

## Example

```
run_unit_tests("DEV-100", "CLAS", "ZCL_DEMO", test_class="ltc_job_logic",
               method="t26_*", timeout=180)
```

## Gotchas

- Exact names go straight to SAP. Patterns, or a method without a test
  class, are resolved from the `testclasses` include first.
- Only methods declared `FOR TESTING` count; `setup`, `teardown`,
  `class_setup`, `class_teardown` never match a pattern.
- A filter that matches nothing lists the test methods that exist.
- A run that times out here may still finish on SAP.

## Related

`syntax_check`, `run_atc`, `update_class_include` (`testclasses`),
`push_local`.
