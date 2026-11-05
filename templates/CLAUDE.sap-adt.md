# Làm việc với SAP qua MCP `sap-adt`

<!-- TEMPLATE: copy vào CLAUDE.md / AGENTS.md của project (hoặc import bằng
     @<đường dẫn tới file này>), điền mọi chỗ <…>, xoá dòng không dùng. -->

## 1. Bối cảnh

- System: `<DEV-100>` (tên trong `list_systems`). **Chỉ làm trên system này.**
- Loại: `<S/4HANA Cloud Public — ABAP Cloud / on-premise>`
- Package làm việc: `<ZDEMO>` — transport: `<DEVK900123>` (`list_transports`)
- Object được phép sửa: `<ZCL_DEMO_*, ZBP_I_DEMO_*>`; ngoài danh sách này: chỉ đọc.
- Case folder (cho `push_local`): `<C:\case\DEMO\>`
- Object test (nếu cần tạo): tên bắt đầu `<ZMCP_TEST_>`, ghi lại để người dùng xoá.
- Dữ liệu thật trên tenant: `<có job interface gửi ACMS, Activate tạo PO thật…>`
- Message class / log của dự án: `<ZDEMO_MSG>`

Cách dùng từng tool (khi nào dùng, tham số, bẫy) nằm trong skill
`sap-adt-<tool>` (cài plugin `adt-mcp`, hoặc copy thư mục `.claude/skills/`
của repo adt-mcp vào `.claude/skills/` của project). File này chỉ giữ bối
cảnh dự án và quy tắc.

## 2. Quy tắc an toàn (bắt buộc)

1. **Đọc trước, ghi sau.** Hỏi người dùng trước mọi thao tác dưới đây, nói rõ
   hệ quả:
   - ghi code: `create_object`, `update_source`, `update_class_include`,
     `activate`, `push_local` (`sync`/`activate`/`deploy`/`accept_sap`),
     `clone_package(dry_run=False)`, `create_transport`,
     `publish_service_binding`, `quick_fix(apply=…)`;
   - xoá: `delete_object` (không hoàn tác được);
   - chạy code: `run_class`, `run_http` khác GET;
   - bật trace: `trace_start`, `sql_trace(on)`.
2. `run_http` **chỉ GET** khi chưa được cho phép. POST/PUT/PATCH/`Activate`
   đổi dữ liệu thật (tạo PO, gửi interface…).
3. Sửa theo case thì dùng `push_local`, không `update_source` từng file: nó
   chặn ghi đè thay đổi của người khác. Gặp `sap_changed` → dừng, hỏi người
   dùng; chỉ `accept_sap` khi được đồng ý.
4. Package có change recording (S/4HANA Cloud): **luôn truyền `transport`**.
   Thiếu nó, SAP tự sinh request và dump, để lại object inactive. Server đỡ
   một phần: `update_source` tự ghi vào request object đang nằm;
   `create_object` thiếu `transport` thì dừng, không tạo gì, và liệt kê các
   request mở dùng được. Không tạo object trong `$TMP` trên Cloud (lỗi
   `S_ABPLNGVS`).
5. `delete_object` chỉ dùng khi người dùng yêu cầu xoá đích danh và system
   bật `allow_delete`. Cái gì đã tạo (kể cả service đã publish) thì báo lại
   để người dùng quyết định xoá.
6. Debug giữ request thật đang chạy: listen vừa đủ, `debug_detach` sớm.
   `debug_break_on` bắt **mọi** request của user (kể cả Eclipse, Fiori, code
   SAP): listen ngắn, `debug_clear_breakpoints` ngay sau.
7. Bật gì thì tắt nấy: `sql_trace(action="off")`, `debug_clear_breakpoints`.
8. Tool trả `WARNING: server code changed …` → nhắc người dùng restart server
   trước khi tin kết quả.
9. Phiên SAP hết hạn được server tự đăng nhập lại và gọi lại tool, không cần
   làm gì. Chỉ khi lỗi còn `session expired` kèm *log in again from the web
   admin* hoặc *auto refresh failed* thì dừng, nhờ người dùng đăng nhập lại
   trên web admin.

## 3. Chọn tool theo câu hỏi

| Cần biết | Dùng | Ghi chú |
| --- | --- | --- |
| Object tên gì, ở package nào, còn inactive không | `search_objects`, `get_object_info` (`objects=[…]` cho nhiều tên) | Kiểm tra tên mới đã tồn tại chưa: `get_object_info(objects=…)` |
| Object nằm trong transport nào | `get_object_info` | Dòng `transport:` |
| On-premise đọc table X, Cloud dùng CDS nào | `api_release_state(objects=["TABL MARA", "TABL VBAK", …])` → dòng `successors:` | Không có successor (vd MAKT): `search_objects(query="I_<từ khoá>*", object_type="DDLS", released=True)` → `cds_dependencies(tree=True)` xem có `FROM <table>` |
| API chuẩn nào được dùng trên ABAP Cloud | `search_objects(query=…, released=True, object_type="DDLS")` → `api_release_state(objects=[…])` | Filter `released` gồm cả C0/key user; chỉ `RELEASED C1` mới dùng trong code được |
| Mã `CB…` là ai / mã user của một người | `find_user` | Tìm theo tên không dấu được |
| Package có gì | `list_package` | |
| Hiểu một class lớn | `get_object_structure` → `get_class_method_source(methods=[…])` | Không đọc cả class |
| Code RAP handler (`lhc_…`) | `get_class_include(include="implementations")` | Số dòng dùng luôn cho breakpoint |
| Đọc nhiều object để sửa | `get_source(to_file=…)` / `get_source(objects=[…], to_dir=…)` rồi đọc file local | Đỡ token, có sidecar hash |
| Signature của API/class chuẩn | `get_source(section="public")` hoặc `find_definition` | `api_release_state` để chắc dùng được trên Cloud |
| Một tên khai báo ở đâu, kiểu gì | `find_definition(line=…, symbol=…)` | Làm việc trên source **đang lưu trên SAP** |
| Ai đang dùng, dùng thế nào | `find_references(snippets=True)` | Trả dòng code từng chỗ dùng |
| Tìm chuỗi/regex trong package | `grep_package` | "No matches" kèm WARNING thì chưa chắc |
| CDS lấy dữ liệu từ đâu | `cds_dependencies`, `get_context` | Cả cây tới bảng: `cds_dependencies(tree=True)`; chiều ngược lại: `find_references` |
| Ai sửa gì, khi nào | `get_object_info`, `get_revisions` → `compare_source` | |
| Dữ liệu thực tế | `data_preview` (ít), `data_preview_batch` (nhiều, ghi file bằng chứng) | Một nguồn, không JOIN |
| Lỗi runtime | `list_dumps` → `get_dump` | |
| Lỗi OData/Fiori | `read_feed(feed="gateway_log")` | |
| Message lỗi phát sinh ở dòng nào | `debug_break_on(message_id=…)` → chạy → `debug_attach` → `debug_stack` | |
| Exception từ đâu ra | `debug_break_on(exception=…)` | |
| Biến bị đổi giá trị ở đâu | breakpoint → `debug_watchpoint(variable=…)` → `debug_step("stepContinue")` | |
| Thử nhánh khác mà không sửa code | breakpoint → `debug_set_variable(name=…, value=…)` → `debug_step` | Hỏi trước: giá trị mới có thể được lưu thật |
| Chậm vì đâu | `trace_start` → chạy → `trace_list` → `trace_analyze`; SQL: `sql_trace` | ST05 xem trong app Fiori (link trong reply) |
| Tham số của job class | `get_job_catalog(class)` → `run_http` GET job service | |
| Code đã đúng chưa | `syntax_check(source=…)` trước khi ghi → `run_unit_tests` → `run_atc` trước transport | |

## 4. Danh mục đủ tool

**[hỏi]** = hỏi người dùng trước khi gọi (ghi, chạy code, bật trace). Không
đánh dấu = chỉ đọc.

**Hệ thống**
- `list_systems` — tên system; gọi đầu tiên. Dòng `WARNING: server code changed` → restart server.
- `check_connection` — system nào vào được, đăng nhập bằng user nào; dùng khi nghi cookie hết hạn.
- `find_user` — tìm user theo mã hoặc tên (không phân biệt hoa thường, dấu); lấy mã `CB…` cho `debug_user`.

**Tìm và điều hướng**
- `search_objects` — tìm theo tên, có `*`; lấy `uri` cho tool khác. Lọc `object_type`, `user`, `released=True` (release theo contract bất kỳ — kể cả C0, key user; xác nhận bằng `api_release_state`).
- `list_package` — object và package con; `recursive=True` để đi sâu.
- `get_object_info` — package, active/inactive, ai sửa lúc nào (mã + tên), nằm trong transport nào; `objects=[…]` kiểm tra nhiều tên, `hashes=True` so với file local.
- `find_references` — where-used; `line`+`column` cho một symbol; `snippets=True` trả dòng code.
- `find_definition` — khai báo + signature của tên tại `line` + `symbol`; `implementation=True` ra khối METHOD.
- `cds_dependencies` — CDS đọc từ đâu (FROM/JOIN/ASSOCIATION); `tree=True` ra cả cây SQL tới bảng (không có association).
- `annotation_chain` — annotation đang có hiệu lực trên CDS entity hoặc một field (`element`), kèm object nguồn (DDLS/DDLX/DTEL); dùng khi sửa annotation mà UI Fiori không đổi.
- `get_context` — source + phụ thuộc đã nén (CDS, BDEF, superclass/interface).
- `api_release_state` — object có dùng được trong code ABAP Cloud không (chỉ C1 + cloud; C0 = chỉ extend), và object thay thế.

**Đọc source**
- `get_source` — source các loại object; `start_line`/`end_line`, `section="public"`, `to_file`, `objects`+`to_dir`; `MSAG` ra text message.
- `get_source_by_uri` — source theo uri lấy từ `search_objects` / `list_package`.
- `get_object_structure` — outline class (method + khoảng dòng); gọi trước khi đọc class lớn.
- `get_class_method_source` — một hoặc nhiều METHOD (`methods=[…]`), kể cả local class RAP.
- `get_class_include` — include `definitions` / `implementations` / `macros` / `testclasses`.
- `get_package_source` — nối source cả package; rất tốn token, chỉ cho package nhỏ.
- `grep_package` — regex trong source cả package, gồm include của class.

**Lịch sử**
- `get_revisions` — các phiên bản (CLAS truyền `include`).
- `get_revision_source` — source một phiên bản cũ (uri từ `get_revisions`).
- `compare_source` — diff phiên bản cũ với bản hiện tại hoặc phiên bản khác.

**Kiểm tra và test**
- `syntax_check` — check cú pháp; truyền `source=` để check code chưa ghi.
- `run_unit_tests` — ABAP Unit; lọc `test_class` / `method`.
- `run_atc` — ATC theo object / `objects` / `package`; package lớn có thể quá `timeout`.
- `pretty_print` — format source theo cài đặt của system; không ghi gì.

**Dữ liệu**
- `data_preview` — vài dòng từ CDS/bảng hoặc một SELECT (một nguồn, không JOIN).
- `data_preview_batch` — tới 200 câu, ghi file bằng chứng vào `out_dir`.

**Hiệu năng và lỗi runtime**
- `trace_start` **[hỏi]** — bật ABAP profiler cho lần chạy tiếp theo của user.
- `trace_list` — các trace đã ghi.
- `trace_analyze` — chỗ tốn thời gian và truy cập DB của một trace.
- `sql_trace` — `status` chỉ đọc; `on` **[hỏi]** / `off`. Bản ghi xem trong app Fiori (link trong reply).
- `list_dumps` — dump ST22 mới nhất, kèm id ngắn cho `get_dump`.
- `get_dump` — nội dung dump: lỗi, đoạn source, call stack.
- `list_feeds` — các feed giám sát có trên system, kèm alias.
- `read_feed` — đọc feed: `gateway_log` (lỗi OData), `dumps`, `system_messages`, `atc`…

**Transport**
- `list_transports` — request đang mở của user; số này truyền vào `transport`.
- `create_transport` **[hỏi]** — tạo workbench request mới.

**Ghi lên SAP** (tất cả **[hỏi]**)
- `create_object` — tạo object; Cloud: luôn có `transport`, không `$TMP`. Thiếu `transport` mà package cần thì tool dừng và liệt kê request. Behavior pool: CLAS + `behavior_definition=<BDEF>` (SAP sinh sẵn handler đủ method), rồi `activate`. Object JSON (SAJC/SAJT job, APLO app log, NROB number range, EVTB, CHDO, SMBC, SMTG…): `creation_properties` = field của wizard (SAJC: `className`), nội dung đọc/sửa bằng `get_source` / `update_source`. CDS ngoài DDLS: DRTY (type), DSFD (scalar function), DRAS (aspect), DTEB (entity buffer). Domain (DOMA), data element (DTEL) và table type (TTYP): `source` là XML của object (domain: kiểu, độ dài, conversion exit, fixed value, value table; DTEL: domain hoặc kiểu có sẵn, 4 label; TTYP: kiểu dòng, loại bảng, key); đọc/sửa bằng `get_source` / `update_source`, mỗi lần ghi thay cả object. Package con: `create_object` DEVC với `package` = package cha. Message class: `create_object` / `update_source` MSAG với XML. Hai object cần nhau (custom entity + class query, table function + class AMDP): tạo cả hai **không** `source`, `update_source(activate=False)` từng cái, rồi `activate(objects=[cả hai])`. DOMA/DTEL/TTYP trong case folder là file `.xml`, mỗi tầng một phase (DOMA → DTEL → TTYP). Trong case folder: `push_local` với `"activate_together": true` trên từng object của nhóm (cùng phase).
- `publish_service_binding` — publish SRVB OData V2/V4 (nút Publish của Eclipse), `unpublish=True` để unpublish; mỗi lần ~2 phút, trả URL service; đã ở trạng thái đó thì không làm gì.
- `update_source` — ghi đè source rồi activate (`activate=False` để activate sau).
- `update_class_include` — ghi một include của class (RAP: `implementations`).
- `activate` — activate một hoặc nhiều object (`objects=[…]` cho object phụ thuộc nhau).
- `push_local` — đẩy case folder: `status` / `check` chỉ đọc SAP; `sync` / `activate` / `deploy` / `accept_sap` **[hỏi]**.
- `clone_package` — `dry_run=True` chỉ in kế hoạch; `dry_run=False` **[hỏi]**.
- `quick_fix` — quick fix của SAP (Ctrl+1) tại một dòng source đã lưu; không `apply` = liệt kê, `apply=N` ghi + activate. Dùng sau khi thêm determination/validation/action vào BDEF để SAP sinh method vào behavior pool.
- `delete_object` — xoá object, không hoàn tác được; cần thêm `allow_delete`. SAP còn thấy object được dùng thì từ chối và không xoá gì. Xoá bộ RAP từ ngoài vào: SRVB → SRVD → DDLX/BDEF → DDLS.

**Debug và chạy code** (cần `allow_debug`)
- `debug_set_breakpoint` — breakpoint theo `line` hoặc `statement=`; `include=`, `condition=`.
- `debug_break_on` — dừng theo câu lệnh / exception / message; bắt mọi request của user.
- `debug_delete_breakpoint` — xoá một breakpoint theo id.
- `debug_clear_breakpoints` — xoá mọi breakpoint server đã đặt; gọi sau mỗi phiên debug.
- `debug_listen` — bắt đầu chờ debuggee ở nền; gọi **trước** khi chạy code.
- `debug_poll` — trạng thái (`listening` / `caught` / …); dùng khi code do Fiori, bgPF hay tiến trình nền chạy.
- `debug_stop_listener` — dừng chờ mà không thả debuggee đang attach.
- `debug_attach` — attach vào debuggee đã `caught`.
- `debug_stack` — call stack tại điểm dừng.
- `debug_variables` — giá trị biến (phải đưa tên; hỗ trợ `-field`, `[n]`, `->attr`).
- `debug_set_variable` **[hỏi]** — đổi giá trị một biến tại điểm dừng; code chạy tiếp với giá trị mới.
- `debug_watchpoint` — dừng khi biến đổi; bỏ trống `variable` để xem danh sách.
- `debug_step` — `stepOver` / `stepInto` / `stepReturn` / `stepContinue` / `stepRunToLine` / `stepJumpToLine`.
- `debug_detach` — thả debuggee chạy tiếp; trả output của lần chạy đang chờ.
- `run_class` **[hỏi]** — chạy class `IF_OO_ADT_CLASSRUN` (F9).
- `run_http` — GET được; khác GET **[hỏi]** vì đổi dữ liệu thật. `api=True` gửi bằng communication user.
- `get_job_catalog` — tham số của job class (catalog + template), trước khi gọi job service.

## 5. Quy trình mẫu

**Phân tích yêu cầu / lỗi** (chỉ đọc):
`search_objects` → `get_object_structure` → `get_class_method_source` →
`find_definition` / `find_references(snippets=True)` → `data_preview` để đối
chiếu dữ liệu. Kết luận kèm bằng chứng: dòng code, file evidence.

**Sửa một object**:
`get_source(to_file=…)` → sửa file → `syntax_check(source=…)` → (hỏi) →
`update_source` / `update_class_include` với `transport` → `run_unit_tests`.

**Sửa cả một case**: `push_local(mode="status")` ngay sau khi đọc source tham
chiếu → sinh/sửa file → `push_local(mode="check")` → (hỏi) →
`push_local(mode="deploy", phase=…)` theo từng phase.

**Tạo service OData** (hỏi trước mỗi bước ghi): `create_object` SRVD →
`create_object` SRVB (`service_definition=…`, `binding_version="V4"`, Web API thêm `binding_category="WEB_API"`) →
`publish_service_binding` (~2 phút) → đợi ~1 phút → `run_http` GET
`<service URL>$metadata` để kiểm tra (403 UCON ngay sau publish là bình thường).

**Chuyển code on-premise (đọc table) sang Cloud (đọc CDS)**: gom mọi table
trong code → `api_release_state(objects=[…TABL…])` → dùng CDS ở dòng
`successors:` (vd MARA → I_PRODUCT, VBAK → I_SALESDOCUMENT, BKPF →
I_JOURNALENTRY). Table không có successor: đoán tên theo nghiệp vụ →
`search_objects(…, released=True)` → `cds_dependencies(tree=True)` để chắc
CDS đó đọc từ table → `api_release_state` phải là `RELEASED C1`. Tên field
CDS khác tên field table: đọc CDS bằng `get_source` để map.

**Debug RAP qua OData** (cần `allow_debug`):
đọc `implementations` để chọn dòng → `debug_set_breakpoint(include=
"implementations", statement=…)` → `debug_listen` → `run_http` (GET; khác GET
phải hỏi) → `debug_attach` → `debug_stack` / `debug_variables` /
`debug_step` → `debug_detach` → `debug_clear_breakpoints`.

**Debug job class**: `get_job_catalog(class)` → `run_http` GET
`<path của job-runner service, nếu system có>?classname=…` (breakpoint trên
GET là đủ chứng minh) → POST chỉ khi được cho phép.

**Trước khi transport**: `syntax_check` → `run_unit_tests` → `run_atc`
(package nhỏ hoặc `objects=[…]`) → `get_object_info` (không còn inactive).

## 6. Tiết kiệm token

- Source trên 20000 ký tự chỉ trả outline: đọc theo method hoặc
  `start_line`/`end_line`, chỉ dùng `full=true` khi thật cần.
- Gom nhiều object vào một lần gọi (`objects=[…]`, tối đa 50).
- `get_package_source` rất tốn: ưu tiên `grep_package` hoặc `find_references`.
- Nhiều câu SELECT: `data_preview_batch` (kết quả ghi file, reply chỉ tóm tắt).
- `push_local(output="json")` khi chỉ cần trạng thái máy đọc được.

## 7. Bẫy đã gặp

- `find_definition`: cột tính từ 0, nên truyền `symbol=`; tool dùng source đang
  lưu trên SAP, file local chưa `sync` có thể lệch dòng.
- `debug_set_breakpoint(statement=…)` lấy dòng **đầu tiên** khớp — tên method
  hay khớp nhầm dòng `METHODS` ở phần DEFINITION.
- RAP handler: breakpoint ở `/source/main` của behavior pool không bao giờ
  dừng; phải dùng `include="implementations"`.
- `run_atc` cho package lớn có thể quá `timeout` (đo trên một tenant test: > 300s).
- `list_transports` cần cấu hình tìm kiếm Transport Organizer (Eclipse tạo khi
  mở view lần đầu).
- `run_http(api=True)` trả 401 → sai `api_username`/`api_password`.
- Vừa publish xong: service trả 403 (UCON) thêm khoảng 1 phút, unpublish ngay
  lúc đó lỗi `Error while creating service interface …_G4BA` — đợi rồi thử lại.
- `<thêm bẫy riêng của dự án>`

## 8. Báo cáo cho người dùng

- Nói đã gọi tool nào, trên system nào, có ghi gì lên SAP không.
- Kết luận kèm bằng chứng (dòng code, kết quả `data_preview`, file evidence).
- Cái chưa kiểm chứng thì nói rõ là chưa kiểm chứng.
- Liệt kê thứ đã tạo hoặc bật mà còn để lại (object test, trace, breakpoint).
