# Tools

The server offers **64 tools**. How and when to use each one is in its skill:
`.claude/skills/sap-adt-<tool>/SKILL.md` (`get_source` →
[sap-adt-get-source](../.claude/skills/sap-adt-get-source/SKILL.md)). This
page is only the index and the conventions shared by all tools.

Marks:

- **core**: also offered with `ADT_MCP_TOOLS=core` (20 tools).
- **write**: needs `allow_write: true` and a package in `write_packages`
  (see [configuration.md](configuration.md#write-safety)).
- **delete**: additionally needs `allow_delete: true`.
- **debug**: needs `allow_debug: true`.
- No mark = read-only, changes nothing on SAP.

## Index

| Group | Tool | Marks |
| --- | --- | --- |
| System | `list_systems` | core |
| | `check_connection` | core |
| | `find_user` | |
| Search and navigation | `search_objects` | core |
| | `list_package` | core |
| | `get_object_info` | core |
| | `find_references` | core |
| | `find_definition` | |
| | `cds_dependencies` | |
| | `annotation_chain` | |
| | `get_context` | core |
| | `api_release_state` | |
| Read source | `get_source` | core |
| | `get_source_by_uri` | core |
| | `get_object_structure` | |
| | `get_class_method_source` | |
| | `get_class_include` | |
| | `get_package_source` | |
| | `grep_package` | core |
| History | `get_revisions` | |
| | `get_revision_source` | |
| | `compare_source` | |
| Check and test | `syntax_check` | core |
| | `run_unit_tests` | core |
| | `pretty_print` | |
| | `run_atc` | |
| Data | `data_preview` | core |
| | `data_preview_batch` | core |
| Performance and runtime errors | `trace_start` | |
| | `trace_list` | |
| | `trace_analyze` | |
| | `sql_trace` | |
| | `list_dumps` | |
| | `get_dump` | |
| | `list_feeds` | |
| | `read_feed` | |
| Transport | `list_transports` | |
| | `create_transport` | write |
| Write | `create_object` | core, write |
| | `update_source` | core, write |
| | `update_class_include` | core, write |
| | `activate` | core, write |
| | `publish_service_binding` | write |
| | `push_local` | core, write |
| | `clone_package` | core, write |
| | `quick_fix` | write |
| | `delete_object` | write, delete |
| Debug and run code | `debug_set_breakpoint` | debug |
| | `debug_break_on` | debug |
| | `debug_delete_breakpoint` | debug |
| | `debug_clear_breakpoints` | debug |
| | `debug_listen` | debug |
| | `debug_poll` | debug |
| | `debug_stop_listener` | debug |
| | `debug_attach` | debug |
| | `debug_stack` | debug |
| | `debug_variables` | debug |
| | `debug_set_variable` | debug |
| | `debug_watchpoint` | debug |
| | `debug_step` | debug |
| | `debug_detach` | debug |
| | `run_class` | debug |
| | `run_http` | debug |
| | `get_job_catalog` | |

`crosstrace_start` / `crosstrace_read` / `crosstrace_stop` are defined but
not offered (`HIDDEN_TOOLS` in `server.py`): on the test tenant they recorded
0 records, so every call was a wasted turn. They have no skill until they are
offered again.

## Common flows

| Task | Calls in order |
| --- | --- |
| Understand a large class | `get_object_structure` → `get_class_method_source` (only the methods needed) |
| Find where something is used or raised | `search_objects` → `grep_package` → `find_references(snippets=True)` |
| Where a name is declared, its signature | `find_definition(line=…, symbol=…)` |
| Check before transport | `syntax_check` → `run_unit_tests` → `run_atc` |
| Change code safely | `get_source(to_file=…)` → edit → `syntax_check(source=…)` → `update_source` / `update_class_include` → `run_unit_tests` |
| Change a whole case of objects | `push_local` (`status` → `sync` → `activate`, or `deploy`) |
| Runtime / OData error | `list_dumps` → `get_dump`; gateway: `read_feed(feed="gateway_log")` |
| Slow | `trace_start` → run → `trace_list` → `trace_analyze`; SQL: `sql_trace(action="on")` → run → `sql_trace(action="off")` |
| Check data | `data_preview` (few) / `data_preview_batch` (many, evidence files) |
| Debug RAP / job | `debug_set_breakpoint` → `debug_listen` → `run_http` / `run_class` → `debug_attach` → `debug_variables` / `debug_step` → `debug_detach` |
| Which line raises a message / exception | `debug_break_on(message_id=… / exception=…)` → `debug_listen` → run → `debug_attach` → `debug_stack` |
| Where a variable changes | stop at a breakpoint → `debug_watchpoint(variable=…)` → `debug_step("stepContinue")` |
| Parameters of a job class | `get_job_catalog(class)` → `run_http` GET on a job-runner service |
| On-premise table → Cloud CDS | `api_release_state(objects=["TABL MARA", …])` → `successors:`; see [cloud-cds-successors.md](cloud-cds-successors.md) |
| Create and publish an OData service | `create_object` SRVD → `create_object` SRVB → `publish_service_binding` → `run_http` GET `$metadata` |
| Debug an API called by a communication user | see [debugging.md](debugging.md#requests-of-a-communication-user-called-from-outside) |

## Conventions shared by all tools

**`system`.** Every tool except `list_systems` and `check_connection` takes
`system` = a name from `list_systems`. A trailing `WARNING: server code
changed …` on those two means the server runs old code: restart it.

**Several objects in one call.** Tools with `objects=[…]` take up to 50
objects, run in parallel; one bad object never fails the rest. Each object is
`{"type": "DDLS", "name": "I_CUSTOMER"}` (`function_group` for FUGR) or the
string `"DDLS I_CUSTOMER"` / `"DDLS:I_CUSTOMER"`. Supported by
`api_release_state`, `get_object_info`, `get_source` (+ `to_dir`),
`get_object_structure` (`class_names`), `activate`, `run_atc`.

**Limits and errors.**

- `get_source` over 20000 characters returns the size and an outline; read a
  part or pass `full=true`. `list_package` returns at most `max_results`
  lines. `data_preview` returns 5 rows by default.
- `grep_package` and `get_package_source` say which sources could not be
  read; "No matches" then comes with a warning that it is not proof.
- Write errors show SAP's own message, not raw XML.
- `activate`, `update_source`, `update_class_include`, `create_object` end
  with `RESULT_JSON {tool, object, ok, status}`; status is `created`,
  `activated`, `activated_with_warnings`, `saved_not_activated` or `error`.
- Files: with `ADT_MCP_FILES=off`, `to_file`/`to_dir`, `push_local` and the
  file options of `data_preview_batch` are refused with the inline
  alternative.
