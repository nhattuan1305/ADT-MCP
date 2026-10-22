# ADT MCP (Python)

Multi-system MCP server for reading and writing ABAP source via SAP ADT,
with a local web admin to configure systems. One process serves both the
MCP endpoint (`/mcp`) and the web admin (`/`).

## Install (Windows)

```bat
git clone https://github.com/NhatPD-VNEXT/ADT-MCP adt-mcp
cd adt-mcp
install.bat        REM creates .venv, installs everything, verifies the import
run.bat            REM starts the server and opens the web admin
```

Only prerequisite: **Python 3.10+** on the machine. `install.bat` finds it via
`py -3` or `python` and skips the Microsoft Store stub; it creates a project
`.venv` so nothing global is touched. Flags:

| Flag | Effect |
| --- | --- |
| `--no-venv` | Install into the Python already on PATH instead of `.venv` |
| `--no-browser` | Skip Playwright (only fine if every system uses basic auth) |

Playwright is installed by default because cookie systems log in through a
browser. It drives the machine's own Chrome/Edge, so there is no browser
download; if neither is installed, run
`.venv\Scripts\python -m playwright install chromium`.

### Configure the new machine

`systems.json` and `cookies/` are gitignored — they hold credentials and are
**never** in the repo. After `install.bat`, pick one:

- **Add the system in the web admin** (`run.bat` → http://127.0.0.1:8765) and
  log in once with the browser flow. Nothing secret has to be copied.
- **Copy `systems.json` + `cookies\` by hand** from a working machine (USB,
  password manager, internal share — not email/chat). Fix the absolute
  `cookie_file` paths afterwards, or re-login from the admin.

Until that is done the server runs and the admin opens, but `list_systems`
reports no systems.

## Install (manual / non-Windows)

```bash
cd adt-mcp
python -m pip install -e ".[refresh]"   # -e matters: config, web/ and cookies/
                                        # are read from the checkout.
                                        # [refresh] = Playwright cookie login
```

## Run

```bash
python -m adt_mcp        # or: adt-mcp
# → http://127.0.0.1:8765  (MCP at /mcp, admin at /)
```

Environment variables (all optional):

| Variable | Default | Purpose |
| --- | --- | --- |
| `ADT_MCP_PORT` | `8765` | Port for MCP + web admin (`run.bat` follows it) |
| `ADT_MCP_HOME` | the checkout | Folder holding `systems.json`, `web/`, `cookies/` |
| `ADT_MCP_SYSTEMS` | `<home>/systems.json` | Explicit path to the systems config |
| `ADT_MCP_TOOLS` | `full` | `core` exposes only the essential tools |
| `ADT_MCP_BROWSER` | `chrome` | Browser channel for cookie login (`msedge`/`chromium`) |
| `ADT_MCP_CDP` | `http://127.0.0.1:9222` | Chrome DevTools endpoint for `mode: "cdp"` |

Set `ADT_MCP_HOME` when the package is installed non-editable or run as a
service from another working directory.

Open http://127.0.0.1:8765 to add SAP systems (URL, client, language, auth).
Config is stored in `systems.json` (gitignored). See `systems.example.json`.
Cookie systems can be (re)authenticated from the web admin via a browser login.

## Connect Claude Code

Add to `.mcp.json`:

```json
{
  "mcpServers": {
    "sap-adt": { "type": "http", "url": "http://127.0.0.1:8765/mcp" }
  }
}
```

## Tools — hướng dẫn dùng từng tool

Server có **53 tool**. Mọi tool (trừ `list_systems`, `check_connection`) nhận
`system` = tên trong `list_systems`, ví dụ `"HAX-100"`. Ký hiệu dùng bên dưới:

- **[core]** — có cả khi chạy `ADT_MCP_TOOLS=core` (21 tool).
- **[ghi]** — cần `allow_write: true` và package khớp `write_packages`
  (xem [Write safety](#write-safety)).
- **[debug]** — cần `allow_debug: true` (xem [Debugging](#debugging)).
- Không ghi gì = chỉ đọc, không thay đổi SAP.

### Quy trình mẫu

| Việc cần làm | Gọi lần lượt |
| --- | --- |
| Hiểu một class lớn | `get_object_structure` → `get_class_method_source` (chỉ method cần) |
| Tìm chỗ dùng / chỗ sinh lỗi | `search_objects` → `grep_package` → `find_references` |
| Sửa code an toàn | `get_source(to_file=…)` → sửa → `syntax_check(source=…)` → `update_source` / `update_class_include` → `run_unit_tests` |
| Sửa cả một case nhiều object | `push_local` (`status` → `sync` → `activate`, hoặc `deploy`) |
| Lỗi runtime / OData | `list_dumps` → `get_dump`; lỗi gateway: `read_feed(feed="gateway_log")` |
| Chậm | `trace_start` → chạy nghiệp vụ → `trace_list` → `trace_analyze` |
| Kiểm tra dữ liệu | `data_preview` (ít) / `data_preview_batch` (nhiều, ghi file bằng chứng) |
| Debug RAP / job | `debug_set_breakpoint` → `debug_listen` → `run_http` / `run_class` → `debug_attach` → `debug_variables` / `debug_step` → `debug_detach` |

### 1. Hệ thống và kết nối

#### `list_systems` [core]
Liệt kê các system đã cấu hình (tên, URL, client, kiểu auth). Gọi đầu tiên để
biết tên `system`.

#### `check_connection` [core]
Thử kết nối mọi system (giống nút Test trên web admin): có vào được ADT không,
đăng nhập bằng user nào. Dùng khi nghi cookie hết hạn hoặc sai cấu hình.

#### `refresh_cookies_for` [core]
`refresh_cookies_for(system)` — đăng nhập headless để lấy cookie mới khi tool
báo `session expired`. Chỉ cho system `auth: cookie` có lưu `username`/
`password`; nếu không, đăng nhập lại từ web admin. Các tool đọc/ghi thường tự
đăng nhập lại một lần trước khi báo lỗi.

### 2. Tìm kiếm và điều hướng

#### `search_objects` [core]
`search_objects(system, query, max_results=20)` — tìm object theo tên, có `*`.
Trả `TYPE NAME — mô tả [uri]`; `uri` dùng cho `get_source_by_uri`,
`find_references`.
```
search_objects("HAX-100", "*MF901_01_VN*")
```

#### `list_package` [core]
`list_package(system, package, recursive=False, max_results=300)` — object và
package con trong một package. Package không tồn tại là lỗi; package rỗng thì
báo rỗng.

#### `get_object_info` [core]
`get_object_info(system, object_type, name)` — package, mô tả, active/inactive,
lần sửa cuối (giờ + user), từng include của CLAS. Không trả source.
`hashes=True` thêm hash từng phần (so được với file `to_file`).
`objects=[{"type":"CLAS","name":"ZCL_A"}, …]` (tối đa 50) để kiểm tra nhiều
tên một lúc, ví dụ tên nào đã tồn tại.

#### `find_references` [core]
`find_references(system, object_uri, line=0, column=0)` — where-used.
`object_uri` lấy từ `search_objects`/`list_package`; truyền `line`+`column`
để tìm chỗ dùng một symbol ở vị trí đó.
```
find_references("HAX-100", "/sap/bc/adt/oo/interfaces/if_apj_rt_run")   # mọi job class
```

#### `cds_dependencies`
`cds_dependencies(system, ddls_name)` — các nguồn phía trên của một CDS view
(FROM / JOIN / ASSOCIATION / COMPOSITION), đọc từ source. Phía dưới (ai dùng
view này) thì dùng `find_references`.

#### `get_context` [core]
`get_context(system, object_type, name, depth=1)` — source đầy đủ của object
kèm phụ thuộc đã nén: DDLS đệ quy theo `depth`; BDEF kèm CDS và class
implementation; CLAS kèm superclass và interface. Object Z được mở ra, object
chuẩn SAP chỉ liệt kê tên.

#### `api_release_state`
`api_release_state(system, object_type, name)` — object có được release cho
ABAP Cloud không (contract C0–C4). Object chưa release kèm danh sách object
thay thế. Nhiều object: `objects=[…]` (tối đa 50), mỗi object một dòng.

### 3. Đọc source

#### `get_source` [core]
`get_source(system, object_type, name, …)` — source của CLAS / PROG / INTF /
INCL / FUGR / DDLS / DDLX / BDEF / SRVD / TABL / VIEW / STRU; `MSAG` trả text
message class.
- `start_line` / `end_line`: chỉ lấy một đoạn.
- `section="public"` (CLAS/INTF): chỉ phần khai báo public, bỏ comment.
- `to_file=<đường dẫn tuyệt đối>`: ghi ra file, chỉ trả danh sách file +
  outline. CLAS ghi thêm các include (tên kiểu abapGit).
- `objects=[…]` + `to_dir=<thư mục>`: nhiều object, mỗi object một file.
- Source trên 20000 ký tự chỉ trả kích thước + outline; muốn lấy hết thì
  `full=true` (tốn token).
```
get_source("HAX-100", "CLAS", "ZCL_MF901_01_VN", to_file="C:\\case\\ZCL_MF901_01_VN.clas.abap")
get_source("HAX-100", "MSAG", "ZRAP_COM_99")
```
Xem thêm [Reading large classes](#reading-large-classes).

#### `get_source_by_uri` [core]
`get_source_by_uri(system, uri)` — source theo ADT uri lấy từ
`search_objects`/`list_package`.

#### `get_object_structure`
`get_object_structure(system, class_name)` — outline class: các khối CLASS và
method kèm khoảng dòng, cho main và các local include (`lhc_…`, `lsc_…`). Gọi
trước khi đọc class lớn. Nhiều class: `class_names=[…]` (tối đa 50).

#### `get_class_method_source`
`get_class_method_source(system, class_name, method)` — một khối
METHOD…ENDMETHOD, kể cả trong local class RAP. `methods=["a","b"]` lấy nhiều
method một lần. Method interface viết `if_x~run`. Khi nhiều local class cùng
có method đó, tool trả danh sách để chọn `local_class`.

#### `get_class_include`
`get_class_include(system, class_name, include, start_line, end_line)` —
include `definitions` | `implementations` | `macros` | `testclasses`. Code RAP
handler nằm trong `implementations`. Số dòng ở đây trùng với số dòng dùng cho
breakpoint `include="implementations"`.

#### `get_package_source`
`get_package_source(system, package, max_objects=50)` — nối source mọi object
trong package. Rất tốn token; thường `grep_package` là đủ.

#### `grep_package` [core]
`grep_package(system, package, pattern, ignore_case=False, max_objects=100)` —
tìm regex trong source cả package, quét luôn local include của class. Kết quả
`NAME:dòng: text` hoặc `NAME[include]:dòng: text`. "Không thấy" kèm cảnh báo
nếu có source không đọc được.
```
grep_package("HAX-100", "ZRAP_IF_VI907_VN", "MODIFY ENTITIES|COMMIT ENTITIES", ignore_case=True)
```

### 4. Lịch sử phiên bản

#### `get_revisions`
`get_revisions(system, object_type, name, include=None)` — các phiên bản
(PROG/CLAS/INTF/FUNC/INCL/DDLS/BDEF/SRVD). CLAS: truyền `include`; FUNC:
truyền `function_group`.

#### `get_revision_source`
`get_revision_source(system, version_uri)` — source một phiên bản cũ
(`version_uri` từ `get_revisions`).

#### `compare_source`
`compare_source(system, object_type, name, version_uri, against="current")` —
diff giữa một phiên bản cũ và bản hiện tại (hoặc phiên bản khác). CLAS: truyền
`include` giống lúc gọi `get_revisions`.

### 5. Kiểm tra và test

#### `syntax_check` [core]
`syntax_check(system, object_type, name, source=None)` — check cú pháp, trả lỗi
+ warning. Truyền `source` để check code **chưa ghi** lên SAP; bỏ trống thì
check bản active.

#### `run_unit_tests` [core]
`run_unit_tests(system, object_type, name, test_class, method, timeout=300)` —
chạy ABAP Unit (CLAS/PROG/FUGR), trả pass/fail từng method. CLAS lọc được theo
`test_class` / `method` (tên, `*` `?`, hoặc danh sách cách nhau dấu phẩy).
Xem [Object info and unit test filters](#object-info-and-unit-test-filters).

#### `pretty_print`
`pretty_print(system, source)` — format source theo cài đặt pretty printer của
system. Không ghi gì.

### 6. Dữ liệu

#### `data_preview` [core]
`data_preview(system, query, max_rows=5, privileged=True)` — xem dữ liệu một
CDS/bảng. `query` là tên entity hoặc một câu SELECT (một nguồn, không JOIN).
Mặc định tự thêm `WITH PRIVILEGED ACCESS`; truyền `privileged=False` để thử
phân quyền.
```
data_preview("HAX-100", "SELECT attachment_uuid, job_status FROM zm90101t_vn", max_rows=10)
```

#### `data_preview_batch` [core]
Chạy tối đa 200 câu `data_preview` trong một lần gọi, ghi kết quả thành file
bằng chứng trong `out_dir`, chỉ trả bản tóm tắt. Xem
[Data preview in batches](#data-preview-in-batches).

### 7. Hiệu năng và lỗi runtime

#### `trace_start`
`trace_start(system, process_type="http", max_executions=3, expires_minutes=60)`
— bật ABAP profiler cho các lần chạy tiếp theo của user. `process_type`:
`http` (Fiori/OData/`run_http`) | `dialog` | `batch`. Sau đó chạy nghiệp vụ.

#### `trace_list`
`trace_list(system, max_runs=20)` — các trace đã ghi (mới nhất trước), kèm
tổng thời gian / ABAP / DB.

#### `trace_analyze`
`trace_analyze(system, trace_uri, top=15)` — phân tích một trace: chỗ tốn thời
gian nhất và các lần truy cập DB (bảng, câu lệnh, số lần, có buffer không).

#### `list_dumps`
`list_dumps(system, from_date="", to_date="", max_dumps=50)` — dump ST22 mới
nhất trước, mỗi dump kèm `uri`. Lọc ngày dạng `yyyyMMddHHmmss`.

#### `get_dump`
`get_dump(system, dump_uri)` — nội dung dump: phân tích lỗi, đoạn source, call
stack.

#### `list_feeds`
`list_feeds(system)` — các feed giám sát hệ thống có (Gateway Error Log, System
Messages, Runtime Errors, ATC…) kèm alias cho `read_feed`.

#### `read_feed`
`read_feed(system, feed, from_date, to_date, user, object, max=50)` — đọc một
feed. `feed` là alias (`gateway_log` / `system_messages` / `dumps` /
`event_log` / `uri_errors` / `atc` / `contract_violations`) hoặc một phần tiêu
đề. Ngày dạng `yyyy-mm-dd`. Lỗi OData thường nằm ở `gateway_log`.

### 8. Transport

#### `list_transports`
`list_transports(system)` — các transport đang mở của user: số, loại, trạng
thái, mô tả. Số này truyền vào `transport` của tool ghi.

#### `create_transport` [ghi]
`create_transport(system, description)` — tạo workbench request mới, trả số
request.

### 9. Ghi lên SAP

Tất cả đều **[ghi]**. Không có tool xoá.

#### `create_object` [core] [ghi]
`create_object(system, object_type, name, package, description, source,
transport, service_definition, binding_version="V2")` — tạo CLAS / PROG / INTF
/ DDLS / DDLX / DCLS / DTEL / DOMA / BDEF / SRVD / SRVB / TABL. Package phải có
sẵn; package transportable cần `transport`. Có `source` thì ghi + activate
luôn. SRVB cần `service_definition` (OData V4: `binding_version="V4"`).

#### `update_source` [core] [ghi]
`update_source(system, object_type, name, source, transport, activate=True)` —
ghi đè source rồi activate. `activate=False` để activate sau (nhiều object một
lần bằng `activate`). Dòng cuối là `RESULT_JSON`.

#### `update_class_include` [core] [ghi]
`update_class_include(system, class_name, include, source, transport,
activate=True)` — ghi một include của class (`main` / `definitions` /
`implementations` / `macros` / `testclasses`). Sửa logic RAP handler thì ghi
`implementations`. Include chưa tồn tại (ví dụ `testclasses`) được tạo trước.

#### `activate` [core] [ghi]
`activate(system, object_type, name)` — activate một object. Nhiều object phụ
thuộc nhau thì activate chung một lần: `objects=[…]` (tối đa 50).

#### `push_local` [core] [ghi]
`push_local(system, dir, mode, phase | objects)` — đẩy một thư mục case
(`manifest.json` + file source) lên SAP theo mode `status` / `sync` / `check` /
`activate` / `deploy` / `accept_sap`. Chặn ghi đè thay đổi của người khác trên
SAP. Xem [Pushing a local case folder](#pushing-a-local-case-folder).

#### `clone_package` [core] [ghi]
`clone_package(system, source_package, target_package, target_system=None,
suffix="_VN", dry_run=True, transport)` — clone mọi object sang package đích
(phải có sẵn), thêm suffix vào tên và sửa tham chiếu chéo trong source.
`dry_run=True` (mặc định) chỉ in kế hoạch. DTEL/DOMA chỉ tạo khung.

### 10. Debug và chạy code

Tất cả đều **[debug]**. Thứ tự và giới hạn chung: xem [Debugging](#debugging).
Ví dụ dưới đây đã chạy thật trên HAX-100.

#### `debug_set_breakpoint`
`debug_set_breakpoint(system, object_type, name, line | statement, occurrence=1,
condition="", include="")` — đặt external breakpoint (theo user ABAP).
- `statement="…"`: server lấy dòng **đầu tiên** chứa chuỗi đó (bỏ qua comment)
  và báo dòng đã chọn. Chọn chuỗi chỉ có ở dòng cần dừng; tên method thường
  khớp nhầm dòng `METHODS` ở phần DEFINITION. `occurrence=2` lấy dòng khớp thứ
  hai.
- `include="implementations"`: bắt buộc cho code RAP handler (`lhc_…`/`lsc_…`).
- `condition`: biểu thức ABAP, chỉ dừng khi đúng, ví dụ
  `condition="lds_head-tempdocno = '2'"`.
- **Giới hạn đã gặp:** đặt 2 breakpoint liên tiếp thì chỉ cái đặt sau cùng
  dừng. Mỗi lần chỉ đặt 1 breakpoint, rồi đi tiếp bằng
  `debug_step(stepRunToLine)`.
```
debug_set_breakpoint("HAX-100", "CLAS", "ZBP_I_MF901_01_VN",
                     include="implementations", statement="CHECK ldt_create IS NOT INITIAL")
debug_set_breakpoint("HAX-100", "CLAS", "ZCL_MF901_01_VN", line=1440,
                     condition="lds_head-tempdocno = '2'")
```

#### `debug_delete_breakpoint`
`debug_delete_breakpoint(system, breakpoint_id)` — xoá một breakpoint theo id
mà `debug_set_breakpoint` trả về.

#### `debug_clear_breakpoints`
`debug_clear_breakpoints(system)` — xoá mọi breakpoint server này đã đặt. Gọi
sau mỗi phiên debug. Breakpoint đặt từ Eclipse không bị ảnh hưởng.

#### `debug_listen`
`debug_listen(system, seconds=0)` — bắt đầu chờ debuggee ở background và trả về
ngay. **Phải gọi trước** khi chạy code. `seconds=0` dùng
`debug_listen_seconds` của system.

#### `debug_poll`
`debug_poll(system)` — trạng thái: `idle` / `listening` / `caught` / `attached`
/ `timeout` / `error`. Dùng khi code do người khác hoặc tiến trình nền chạy (bấm
trên Fiori, bgPF, task song song): gọi đến khi thấy `caught`.

#### `debug_stop_listener`
`debug_stop_listener(system)` — dừng listener mà không thả debuggee đang
attach.

#### `debug_attach`
`debug_attach(system)` — attach vào debuggee đã `caught`. Sau đó mới đọc stack,
biến, step được.

#### `debug_stack`
`debug_stack(system)` — call stack tại điểm dừng. Cho biết request đến từ đâu,
ví dụ OData `UPDATE_ENTITY`, saver RAP, hay `RS_ABAP_PARALLEL` (task song song).

#### `debug_variables`
`debug_variables(system, names)` — giá trị biến tại điểm dừng. Phải đưa tên;
không có lệnh liệt kê biến trong scope. Hỗ trợ đường dẫn:
- `LDS_HEADER-FILENAME` (field), `LDT_ROWS` (bảng → số dòng × cột),
  `LDT_CREATE[1]-%TARGET` (dòng thứ n),
- `LO->ATTR`, `LO->IF_X~ATTR` (thuộc tính object, kể cả qua interface).
```
debug_variables("HAX-100", ["LDS_REPORTED-PURCHASEORDERITEM[1]-%MSG->IF_T100_MESSAGE~T100KEY-MSGID",
                            "LDS_REPORTED-PURCHASEORDERITEM[1]-%MSG->IF_T100_DYN_MSG~MSGV1"])
```

#### `debug_step`
`debug_step(system, step_type="stepOver", target_uri="")` — `stepInto` /
`stepOver` / `stepReturn` / `stepContinue` / `stepRunToLine` / `stepJumpToLine`;
trả call stack mới. Hai kiểu sau cần `target_uri`:
- class: `/sap/bc/adt/oo/classes/<class>/source/main#start=<dòng>`
- RAP handler: `/sap/bc/adt/oo/classes/<class>/includes/implementations#start=<dòng>`

#### `debug_detach`
`debug_detach(system)` — thả debuggee cho chạy tiếp đến hết, xoá trạng thái phiên.
Trả luôn kết quả của `run_class`/`run_http` đang chờ (ví dụ `HTTP 204`).

#### `run_class`
`run_class(system, name)` — chạy class `IF_OO_ADT_CLASSRUN` (F9 trong Eclipse),
trả console output. Chạy nền: dừng ở breakpoint thì báo `caught`.

#### `run_http`
`run_http(system, method, path, body, body_base64, content_type, accept,
headers)` — gửi một HTTP request tới chính tenant đó, chạy nền như `run_class`.
Dùng để chạy code chỉ HTTP mới tới được: RAP behavior qua OData, job class qua
service `ZSRV_ADT_PLUGIN_EXEC_JOBCLASS`, service HTTP tự viết.
- `path` là path trên tenant (bắt đầu bằng `/`), giữ nguyên query; tự thêm
  `sap-client`.
- Trả `HTTP <status> <content-type>` + body, kể cả khi lỗi 4xx/5xx.
- CSRF token tự xử lý. `headers` thêm được `If-Match`, `Content-Disposition`…
  (không đặt được `Cookie`, `Authorization`, `X-CSRF-Token`).
- `body_base64` để gửi file nhị phân (XLSX…).
- **Mọi method khác GET đều thay đổi dữ liệu thật.** Khi chỉ cần kiểm tra,
  dùng GET.

RAP (OData V4 draft) — đường dẫn gốc
`/sap/opu/odata4/sap/<srvb>/srvd/sap/<srvd>/0001/`, entity set là alias trong
SRVD:

| Việc | Request | Handler chạy |
| --- | --- | --- |
| Đọc | `GET <Set>?$top=2&$select=…` | `get_instance_features`, read |
| Tạo draft | `POST <Set>`, `body="{}"` | create, determination on modify (nếu có field) |
| Upload file | `PUT <Set>(<key>,IsActiveEntity=false)/<Field>`, `body_base64`, `Content-Type`, header `Content-Disposition: inline; filename="x.xlsx"`, `If-Match: *` | determination on modify theo field đó |
| Gọi action | `POST <Set>(<key>,IsActiveEntity=true)/SAP__self.<Action>`, `body="{}"`, `If-Match: *` | action |
| Save | `POST <Set>(<key>,IsActiveEntity=false)/SAP__self.Activate`, `If-Match: *` | validation, determination on save, saver (`save_modified`) |
| Đếm con | `GET <Set>(<key>,IsActiveEntity=false)/_items/$count` | — |

Job class (dùng GET để kiểm tra, POST mới chạy `execute()`):
```
run_http("HAX-100", "GET", "/sap/bc/http/sap/zsrv_adt_plugin_exec_jobclass?classname=ZCJ_VI907_01_VN")
  → HTTP 200 text/html  {"P_IFID":""}          # JSON tham số mẫu
run_http("HAX-100", "POST", "/sap/bc/http/sap/zsrv_adt_plugin_exec_jobclass?classname=ZCJ_VI907_01_VN",
         body='{"P_IFID":"…"}')                 # chạy execute() thật
```

Code chạy qua bgPF hoặc `cl_abap_parallel` vẫn bắt được: đặt breakpoint trong
code đó, `debug_listen`, gửi request kích hoạt (ví dụ `Activate`), rồi
`debug_poll` đến khi `caught`. Mỗi lần chỉ giữ một debuggee.

## Reading large classes

Do not read a large class in full. Get the outline first, then fetch only
the part you need:

```
get_source(system, object_type, name, to_file="C:\case\abap\ZCL_X.clas.abap")
  → writes the source to the file and returns only file names + outline.
    A CLAS also writes its non-empty includes next to it, named like
    abapGit: ZCL_X.locals_def / .locals_imp / .macros / .testclasses.abap.
    Then Grep / Read only the part you need from the file.
    A sidecar ZCL_X.clas.abap.json records system, object, time and per
    file the SAP hash and change time. On the next download, a file named
    in the old sidecar that is no longer produced (an include that became
    empty) is deleted; a file not in it is never deleted (WARNING instead).
    The path must not go through a symlink or junction.

get_source(system, "CLAS" | "INTF", name, section="public")
  → only the public declarations (class header + PUBLIC SECTION, or the
    whole interface), comments removed. For method signatures of a
    standard class/interface.

get_object_structure(system, class_name)
  → per part (main / local include): CLASS blocks and methods with line ranges
    implementations (421 lines)
      lhc_zi_mi902_01 DEFINITION 1-70
      lhc_zi_mi902_01 IMPLEMENTATION 72-421
        process 77-190
        get_data 282-342

get_class_method_source(system, class_name, method, local_class?)
  → one METHOD…ENDMETHOD block, also from local classes (RAP lhc_*/lsc_*)
    * lhc_zi_mi902_01=>get_data  implementations:282-342
get_class_method_source(system, class_name, methods=["get_data", "send"])
  → several blocks from one fetch, separated by a blank line

get_class_include(system, class_name, include, start_line?, end_line?)
get_source(system, object_type, name, ..., start_line?, end_line?)
  → only that line range (1-based, inclusive), e.g. a DEFINITION block
```

- The outline skips includes that only hold the SAP template comment.
- A method implemented by several local classes (e.g. `validate` in
  `lhc_a` and `lhc_b`) returns the candidates; call again with
  `local_class`.
- Interface methods are named as in the source: `if_rap_query_provider~select`.
- Line numbers are per part, so they match `get_class_include` and the
  header of `get_class_method_source`.

Measured on HAX: `ZBP_I_MI902_01` is 16,728 characters in full (main + 4
includes); its outline is 351 characters and one method (`get_data`) is
1,604. Measured on VNEXT with `section="public"`: `IF_BALI_LOG` 8,112 →
2,933 characters, `CL_BOTD_MOCKEMLAPI_BO_TEST_ENV` 10,295 → 495.

## Object info and unit test filters

```
get_object_info(system, object_type, name)
  CLAS ZCL_MCP_DEBUG_DEMO  ZCL_MCP_DEBUG_DEMO
  package:  ZVNEXT_003
  status:   active            (or: inactive (a version is waiting for activation))
  changed:  2026-10-02 10:24:37 +07:00 by CB9980000020
  created:  2026-08-13 by CB9980000020
  includes: (CLAS only) change time and user per include, INACTIVE flag

get_object_info(..., hashes=True)
  → also reads the source and adds hash=<source_hash> per include (or a
    hash: line), the same hash as the to_file sidecar and push_local.

run_unit_tests(system, "CLAS", name, test_class="ltc_job_logic", method="t26_*", timeout=180)
```

- `test_class` / `method` (CLAS only) take names, `*` `?` patterns or comma
  lists. Exact names go straight to SAP; patterns, or a method without a
  test class, are resolved from the `testclasses` include first. `setup`,
  `teardown`, `class_setup`, `class_teardown` never match a pattern.
- A filter that matches nothing lists the test methods that exist.
- `timeout` is in seconds (default 300, 10–3600). A run that times out on
  our side may still finish on SAP.

## Several objects in one call

Max 50 objects per call, run in parallel. One bad object never fails the
rest. Each object is `{"type": "DDLS", "name": "I_CUSTOMER"}`
(`function_group` for FUGR) or the string `"DDLS I_CUSTOMER"`.

```
api_release_state(system, objects=[...])
  I_CUSTOMER DDLS RELEASED C1
  ZOLD DDLS NOT RELEASED (state: NOT_RELEASED)
    successors: I_NEW          (only for an unreleased object)

get_object_info(system, objects=[...])
  CLAS ZCL_X package=ZPKG active changed=2026-10-02 10:24 by CB2
  CLAS ZCL_NO not found       (replaces a chain of search_objects)

get_source(system, objects=[...], to_dir="C:\\abs\\folder")
  one file per object (zi_a.ddls.asddls, zcl_x.clas.abap, ...) and the
  file list + outline per object, like get_source with to_file.

get_object_structure(system, class_names=["ZCL_A", "ZCL_B"])
```

The single-object form of each tool is unchanged. `activate(system,
objects=[...])` activates several objects in one activation.

## Limits and error reporting

- `data_preview` returns 5 rows by default (`max_rows` for more). A query
  over 250 characters is wrapped into lines automatically; SAP cuts a line at
  255 characters, which used to break the statement.
- `get_source` over 20000 characters returns the size and an outline instead;
  read a part (`get_class_method_source`, `start_line`/`end_line`) or pass
  `full=true`. `list_package` returns at most `max_results` (300) lines.
- `grep_package` and `get_package_source` say which sources could not be read.
  "No matches" then comes with a warning that it is not proof; a dead session
  is an `Error:` (the server logs in again and reruns).
- Write errors show SAP's own message, not raw XML. `update_source` on a dead
  session or a missing object says so.
- `activate`, `update_source`, `update_class_include` end with
  `RESULT_JSON {tool, object, ok, status}`; status is `activated`,
  `activated_with_warnings`, `saved_not_activated` or `error`.
- A class include that was never created reads as "does not exist yet; empty",
  not an error. `list_package` tells an unknown package (error) from an empty
  one. `push_local status` lists a missing local file as `local_missing`.
  `compare_source` takes `include` to compare the same class include.

## Data preview in batches

`data_preview_batch` runs up to 200 `data_preview` queries in one call
(4 in parallel; one by one with `stop_on_error=true`). It only reads SAP;
the only files it writes are inside `out_dir`.

```
data_preview_batch(system, out_dir?, queries=[...] | file="C:\\...\\q.json",
                   output="table" | "json" | "both", overwrite=False,
                   stop_on_error=False)

queries: [{"id": "find-open", "sql": "SELECT ... FROM I_SalesDocumentItem WHERE ...",
           "max_rows": 5, "return_rows": 5},           # rows shown in the reply
          {"id": "1-1/01", "sql": "SELECT ... FROM zv907t_vn WHERE ...",
           "out": "1-1/01.txt"}]                       # written under out_dir
```

- `sql` is a SELECT or an entity name, with the same limits as
  `data_preview` (one table/CDS, no JOIN). `max_rows` defaults to 5.
- `file` holds `{"queries": [...]}`. Passing `queries` inline saves the
  agent one tool call.
- Input is checked before any SAP call: absolute `file`/`out_dir`, unique
  `id`, `out` inside `out_dir` (no `..`, no absolute path, no two queries
  on one file, case-insensitive), `return_rows <= max_rows`, at most 200.
- `overwrite=False`: a query whose `out` file exists is not run and its
  file is kept.
- All queries run before any file is written. An expired SAP session writes
  nothing; the server logs in again and reruns the whole batch.

Evidence file (UTF-8, LF; the format of the sap-evidence skill):

```
[data_preview] system VNEXT | 2026-10-02 12:02
SELECT SalesDocument FROM I_SalesDocumentItem
SALESDOCUMENT
0000000004
0000000005
(2 of 209 rows)
```

- Column names are as SAP returns them: upper case.
- Values are SAP's internal format: leading zeros kept, dates `20250422`.
  Tabs and line breaks in a value become spaces, trailing blanks are
  dropped, values over 200 characters are cut with `…`.
- Last line: `(1 row)`, `(N rows)`, or `(N of M rows)` when `max_rows` cut
  the result. A `COUNT(*)` (aggregates without GROUP BY) is always `(1 row)`.
- A failing query with `out` still gets its file, with
  `ERROR: <SAP message>` as line 3.

## Pushing a local case folder

`push_local` writes a folder of source files to SAP, one phase per call.
The folder holds `manifest.json` and the files it names:

```json
{"case": "VI907_VN", "system": "VNEXT", "package": "ZVNEXT_003",
 "objects": [
  {"type": "DDLS", "name": "ZI_VI907_01_VN", "action": "create", "phase": 1,
   "description": "...", "files": {"main": "DDLS/ZI_VI907_01_VN.ddls"}},
  {"type": "CLAS", "name": "ZBP_I_VI907_01_VN", "action": "create", "phase": 3,
   "files": {"main": "CLAS/ZBP_I_VI907_01_VN.main.abap",
             "implementations": "CLAS/ZBP_I_VI907_01_VN.implementations.abap"}},
  {"type": "SRVB", "name": "ZSB_U4_VI907_01_VN", "action": "create", "phase": 5,
   "service_definition": "ZSD_VI907_01_VN", "binding_version": "V4", "files": {}}
 ]}
```

- Types: TABL, DDLS, DDLX, DCLS, BDEF, SRVD, CLAS, INTF, PROG (source) and
  SRVB (created only, no source). CLAS roles: main, definitions,
  implementations, macros, testclasses.
- `action: create` creates the object when it is missing; `action: edit`
  never creates. An existing object must be in the manifest's package.
- `purpose: "ut"` (optional) marks a unit test manifest; see `activate`.
- Objects run in manifest order. Pass exactly one of `phase` or
  `objects: ["TYPE:NAME", ...]` (`status` also accepts neither = all objects;
  `accept_sap` needs `objects`).

Modes:
- `sync` — create missing objects, write each file that differs from SAP as
  **inactive**, then check the object with the local sources. Never activates.
  Per object it refuses, writing nothing:
  - an existing object with `action: create` that this case did not create
    (no `created_by_this_manifest` mark for this system, package and case in
    the state): change the manifest to `edit`;
  - a part whose SAP source changed since its baseline (`sap_changed`), e.g.
    an edit in Eclipse: merge it into the local file, or, after the user
    agrees, run `accept_sap` for that object;
  - a part of an existing object with no baseline yet: run `status` first.

  Every part is checked before any is written, so a class is never half
  written. The state is saved right after each part is written and read
  back. `RESULT_JSON` lists `written_roles` per object.
- `check` — check local files of objects already on SAP; writes nothing.
  SAP does not check an object that does not exist.
- `activate` — activate the scope in one call. Refused, with nothing sent to
  SAP, unless the last sync checked clean and neither the files nor the SAP
  source changed since (e.g. an edit in Eclipse). Activating a class also
  activates its parts the manifest did not write, so it is also refused when
  a class part not in the manifest has an inactive version that differs from
  the active one (comment-only differences such as SAP's template do not
  count). With `purpose: "ut"`, a listed part other than `testclasses` may
  only differ in friend declarations (`CLASS ltc DEFINITION DEFERRED [FOR
  TESTING]`, `... LOCAL FRIENDS ltc`, a `FRIENDS ltc` clause); other changes
  are listed in the refusal.
- `deploy` — `sync`, then `activate`, then ABAP Unit of every `CLAS` in the
  scope that has a `testclasses` file, in one call and one reply
  (`== 1 sync ==`, `== 2 activate ==`, `== 3 unit tests ==`, then a `SUMMARY
  deploy` line). It stops at the first failing step:
  - a check error in sync: nothing is activated, no tests run;
  - an activation refusal or error: no tests run;
  - a failing test: the code stays active (tests cannot undo it).

  A clean class shows one summary line; a failing one lists its failed
  methods. `RESULT_JSON` has `stopped` (`sync` / `activate` / `tests` /
  null) plus `sync`, `activate` and `tests` per object. The refusals of
  `sync` and `activate` apply unchanged.
- `status` — compare each local file with SAP's current source by hash;
  writes nothing, prints no source. Per file: `same`, `local_changed`,
  `sap_changed`, `both_changed` (from `.push-state.json`), `differs` (never
  synced, so unknown which side), `missing`, and `extra_on_sap` for a class
  include that has code on SAP but is not in the manifest (an include with
  only SAP's template comment does not count). Per object: active or not,
  package, last change time and user. If the object is inactive, it also
  says whether the active version still differs. An object is `ok` only when
  every entry is `same`; then the local files hold all of its code and can
  be read instead of reading SAP again. `status` writes nothing to SAP, but
  records SAP's current hash as the **baseline** of each file that has none
  yet. It never moves an existing baseline, so an edit made on SAP after it
  stays visible as `sap_changed`. Run it right after reading the reference
  sources, before generating code.
- `accept_sap` — take SAP's current source as the new baseline of the named
  objects, so the next `sync` writes the local files over it. Writes nothing
  to SAP. Use it only after the user agreed to overwrite.

`output` (all modes): `both` (default) prints the table, `SUMMARY` and
`RESULT_JSON`; `table` leaves out `RESULT_JSON`; `json` prints only the
`RESULT_JSON` line.

Typical flow, per phase: `sync` → fix files until clean → `activate` → next
phase. A phase that uses objects of an earlier phase must wait until those
are active: SAP checks against active versions ("does not exist or is not
active").

Output is one line per object plus `SUMMARY` and a one-line `RESULT_JSON`;
errors point at the local file, e.g.
`DDLS/ZI_ZZPL_T01.ddls:7:6 E: The column NoSuchFieldZz is unknown`.
State is kept in `<dir>/.push-state.json`; a rerun after a failure repeats
nothing that already landed.

## Debugging

The tenant must expose the ADT debugger; check with

```
GET /sap/bc/adt/compatibility/graph   → COM.SAP.ADT.DEBUGGER :: userRequestDebugging
```

Enable it per system in `systems.json` — it is **off by default**, separately
from `allow_write`, because `run_class` executes arbitrary ABAP:

```json
"allow_debug": true,
"debug_timeout": 600,
"debug_listen_seconds": 120
```

The flow, in order:

```
debug_set_breakpoint  → statement="…" lets the server find the executable line
debug_listen          → returns at once; the listener runs in the background
run_class / run_http  → run the code WHILE the listener waits
debug_poll            → state: listening → caught
debug_attach
debug_stack / debug_variables / debug_step
debug_detach          → releases the debuggee and returns the run's output
```

`debug_variables` needs explicit names — read the source first. There is no
working "list what is in scope" call on this platform: `getChildVariables`
answers with `ME` alone whatever parent it is asked for.

Two things follow from how SAP works, not from choices made here:

- **Run the code while the listener is waiting.** A debuggee is only trapped by
  a listener that was already registered. `debug_listen` therefore returns
  immediately instead of blocking.
- **A breakpoint freezes the HTTP request that started the code.** `run_class`
  runs in the background for that reason, and the console output only arrives
  at `debug_detach` (or a later `debug_poll`).

### Debugging a Fiori app (RAP action, determination, validation)

Nothing here runs the code — you do, by clicking in the browser. An external
breakpoint is keyed on the ABAP *user*, so it traps any session of that user,
including the OData request the Fiori UI sends.

```
debug_set_breakpoint  VNEXT CLAS ZBP_I_FLIGHT_013 \
                      include="implementations" statement="READ ENTITIES"
debug_listen          VNEXT seconds=600      ← wide enough to switch to the browser
      … now trigger the action in the Fiori app …
debug_poll            VNEXT                  → state: caught
debug_attach / debug_stack / debug_variables / debug_step
debug_detach          VNEXT                  → the OData request completes
```

`run_class` plays no part in this flow.

Two things decide whether it works:

- **`include="implementations"`.** RAP handler code (`lhc_…` classes, where
  actions, determinations and validations live) is in the class's Local Types
  include. A behavior pool's `/source/main` is an empty shell — a breakpoint
  there never fires. The returned id shows where it really landed
  (`…INCLUDE=…CCIMP.LINE_NR=131`).
- **Same ABAP user.** The Fiori session must run as the user in
  `/sap/bc/adt/core/http/systeminformation`. A different login is a different
  user and is never trapped.

While you sit at the breakpoint the OData request is held open, so the Fiori UI
spins and can hit its own gateway timeout — detach promptly. Leaving a
breakpoint armed with no listener is not dangerous, though: measured on the
tenant, the code simply runs straight through.

### Without the browser: `run_http` (RAP behavior, job classes)

`run_http` sends the request yourself, from the exec channel, in the background
like `run_class` — so a breakpoint reports `caught` the same way. Everything a
behavior pool does is reached through its OData service: actions directly,
determinations and validations through the create / PATCH / `Activate` that
triggers them.

```
debug_set_breakpoint  NKK-080 CLAS ZBP_I_MF904_02 include="implementations" statement="…"
debug_listen          NKK-080
run_http              NKK-080 POST "/sap/opu/odata4/sap/zsb_u4_mf904_01/srvd/sap/zsd_mf904_01/0001/ImportHistoryHeader(AttachmentUUID=…,IsActiveEntity=true)/SAP__self.Post"
                      body="{}" content_type="application/json" headers={"If-Match": "*"}
debug_poll / debug_attach / …
```

Job classes run through the `ZSRV_ADT_PLUGIN_EXEC_JOBCLASS` HTTP service
(package `ZRAP_ADT_PLUGIN_VN`), which calls `execute()` inside the request:

```
run_http  NKK-080 GET  "/sap/bc/http/sap/zsrv_adt_plugin_exec_jobclass?classname=ZCL_X"   → parameter JSON
run_http  NKK-080 POST "/sap/bc/http/sap/zsrv_adt_plugin_exec_jobclass?classname=ZCL_X"  body=<that JSON, filled in>
```

`execute()` then runs in a dialog request, not in an application job: code that
reads its job context (`cl_apj_rt_api`, `sy-batch`) behaves differently.

Anything but GET changes real data — an `Activate` that creates purchase orders
creates them. Code started through `cl_abap_parallel`, bgPF or events runs in
its own session: it is a separate debuggee, and only one is held at a time.

### Cost on cloud

The ABAP session *is* the `SAP_SESSIONID` cookie, so the debugger's isolated
channels each need their own login. The first `debug_listen` and the first
`run_class` on a system therefore take ~20–25s while a headless login runs;
afterwards the sessions are reused. Channel cookies land in
`cookies/<system>.debug.txt` / `.exec.txt` and are gitignored like the rest.

Breakpoints set here are **external** breakpoints keyed on the ABAP user, so
leaving one behind would pop the debugger open on a real session later. The
server deletes everything it set when it shuts down; `debug_clear_breakpoints`
does it on demand. The `ideId` is `adt-mcp`, distinct from Eclipse's, so your
IDE breakpoints are never touched.

## Write safety

Writes are **off by default**. Per system in `systems.json`:
- `allow_write: true` — required to enable any create/update.
- `write_packages: ["Z*", "$TMP"]` — target package must match (default).
- `write_objects: ["ZCL_MF901_*", "ZBP_I_MF901_*"]` — optional: the object
  name must also match one pattern. Left out = no object-level restriction.

Delete is intentionally **not** supported.

## Token economy

Tool schemas are sent to the model on every turn. Set `ADT_MCP_TOOLS=core`
to expose only the 21 tools marked **[core]** above (smaller schema); default
`full` exposes all 53, including the debugger. Descriptions are kept terse.

```bash
ADT_MCP_TOOLS=core python -m adt_mcp
```

## Security

- `systems.json`, `cookies/`, `*-cookies.txt` hold session secrets and are
  gitignored — never commit them.
- The server binds `127.0.0.1` only.
- **Stored passwords are plaintext.** A `username`/`password` is only kept to
  enable headless cookie refresh (`refresh_cookies_for`). For real systems
  prefer the cookie flows that store **no** password:
  - `mode: "browser"` — log in once in a visible browser; only session cookies
    are saved (the persistent profile keeps SSO so re-login is rare).
  - `mode: "cdp"` — attach to your already-authenticated Chrome.
  If you must keep a password, store it in an OS keyring / secrets manager and
  inject it into `systems.json` at deploy time rather than committing it.
