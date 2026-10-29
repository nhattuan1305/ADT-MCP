# Testing

## Unit tests

They always run against this checkout's `src/`:

```bash
python -m pip install -e ".[test]"
python -m pytest
```

`tests/test_skills.py` checks that every MCP tool the server offers has a
skill in `.claude/skills/` and that no skill is left for a removed tool.

## Kiểm thử toàn bộ tool trên một system

Thứ tự nên dùng: đọc trước, ghi sau, ghi chỉ vào object test riêng trong một
package dev có transport. Ghi lại object đã tạo để xoá sau (`delete_object`
nếu system bật `allow_delete`, hoặc xoá bằng Eclipse).

1. **Kết nối:** `list_systems` → `check_connection`.
2. **Tìm và đọc (không ghi gì):** `search_objects`, `list_package`,
   `get_object_info` (thêm `objects=[…]`, `hashes=True`), `find_references`
   (cả `snippets=True`), `find_definition` (biến local, method cùng class,
   method của interface chuẩn), `cds_dependencies`, `annotation_chain`,
   `get_context`, `api_release_state`, `get_source` (các dạng `start_line`,
   `section="public"`, `to_file`, `objects`+`to_dir`, `MSAG`),
   `get_source_by_uri`, `get_object_structure`, `get_class_method_source`,
   `get_class_include`, `grep_package`, `get_package_source`,
   `get_revisions` → `get_revision_source` → `compare_source`,
   `syntax_check` (cả `source=` có lỗi cố ý), `run_unit_tests`,
   `pretty_print`, `run_atc` (vài object, rồi một package nhỏ),
   `data_preview`, `data_preview_batch`, `list_dumps` → `get_dump`,
   `list_feeds` → `read_feed`, `list_transports`, `find_user`,
   `get_job_catalog` (theo class, template, catalog).
3. **Ghi:** `create_object` (có `transport`) → `update_source(activate=False)`
   → `activate` → `update_class_include` (`testclasses`) → `run_unit_tests`.
   `quick_fix` (liệt kê, rồi `apply`). `push_local`: `status` → `sync` →
   `activate` → `deploy`; sửa object trên SAP để thấy `sap_changed` và `sync`
   từ chối, rồi `accept_sap` → `sync`. `clone_package` chạy `dry_run=True`.
   `create_object` SRVD/SRVB → `publish_service_binding` (rồi
   `unpublish=True`). Cuối cùng `delete_object` các object test.
4. **Debug:** `debug_set_breakpoint` (một cái có `condition`) →
   `debug_listen` → `run_class` → `debug_poll` → `debug_attach` →
   `debug_stack` / `debug_variables` / `debug_step` (`stepOver`,
   `stepContinue`) → `debug_detach` (trả output) → `debug_clear_breakpoints`.
   Sau đó `debug_break_on` với `exception=` và `message_id=` trên một class
   test có `1 / 0` và `MESSAGE … INTO`; `debug_watchpoint` trên một biến đổi
   trong vòng `DO`.
5. **Trace:** `trace_start(max_executions=1)` → chạy nghiệp vụ → `trace_list`
   → `trace_analyze`. Trace chỉ bắt request của chính user đang đăng nhập.
   `sql_trace` on → off (nhớ tắt).
6. **`run_http`:** chỉ GET. `api=True` trả 401 nghĩa là
   `api_username`/`api_password` sai.

Claude Code ở auto mode có thể chặn `run_class` / `trace_start` ("Modify
Shared Resources"); cho phép hai tool đó trong settings trước khi test.
