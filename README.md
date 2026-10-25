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

The server loads its code once at start: after editing `src/`, restart it.
Until then `list_systems` and `check_connection` end with
`WARNING: server code changed after this process started … — restart the server`.

Tests (they always run against this checkout's `src/`):

```bash
python -m pip install -e ".[test]"
python -m pytest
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
| `ADT_MCP_FILES` | `on` | `off` on a server that runs on another machine (phone, VPS): `to_file`/`to_dir`, `push_local`, `data_preview_batch` `file`/`out_dir`/`out` are refused with the inline alternative, because a path there names the server's disk, never the caller's |

Every request carries `sap-language` = the system's `language`, so texts
(ATC, dumps, feeds, check messages, `$metadata` labels) come in that language
whatever the session's logon language is. Set `language` to `EN` in the web
admin or `systems.json` for English output.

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

### Bối cảnh cho agent

[templates/CLAUDE.sap-adt.md](templates/CLAUDE.sap-adt.md) là file mẫu cho
agent đọc trước khi làm việc với SAP: bối cảnh dự án (system, package,
transport, object được sửa), quy tắc an toàn, chọn tool theo câu hỏi, quy
trình mẫu, bẫy đã gặp. Copy nội dung vào `CLAUDE.md` / `AGENTS.md` của
project, hoặc thêm một dòng import `@<đường dẫn>/templates/CLAUDE.sap-adt.md`,
rồi điền các chỗ `<…>`.

## Tools — hướng dẫn dùng từng tool

Server có **60 tool**. Mọi tool (trừ `list_systems`, `check_connection`) nhận
`system` = tên trong `list_systems`, ví dụ `"HAX-100"`. Ký hiệu dùng bên dưới:

- **[core]** — có cả khi chạy `ADT_MCP_TOOLS=core` (20 tool).
- **[ghi]** — cần `allow_write: true` và package khớp `write_packages`
  (xem [Write safety](#write-safety)).
- **[debug]** — cần `allow_debug: true` (xem [Debugging](#debugging)).
- Không ghi gì = chỉ đọc, không thay đổi SAP.

### Quy trình mẫu

| Việc cần làm | Gọi lần lượt |
| --- | --- |
| Hiểu một class lớn | `get_object_structure` → `get_class_method_source` (chỉ method cần) |
| Tìm chỗ dùng / chỗ sinh lỗi | `search_objects` → `grep_package` → `find_references(snippets=True)` |
| Một tên trong code khai báo ở đâu, signature gì | `find_definition(line=…, symbol=…)` |
| Kiểm tra trước khi transport | `syntax_check` → `run_unit_tests` → `run_atc` |
| Sửa code an toàn | `get_source(to_file=…)` → sửa → `syntax_check(source=…)` → `update_source` / `update_class_include` → `run_unit_tests` |
| Sửa cả một case nhiều object | `push_local` (`status` → `sync` → `activate`, hoặc `deploy`) |
| Lỗi runtime / OData | `list_dumps` → `get_dump`; lỗi gateway: `read_feed(feed="gateway_log")` |
| Chậm | `trace_start` → chạy nghiệp vụ → `trace_list` → `trace_analyze`; SQL: `sql_trace(action="on")` → chạy → `sql_trace(action="off")` → mở link Fiori |
| Kiểm tra dữ liệu | `data_preview` (ít) / `data_preview_batch` (nhiều, ghi file bằng chứng) |
| Debug RAP / job | `debug_set_breakpoint` → `debug_listen` → `run_http` / `run_class` → `debug_attach` → `debug_variables` / `debug_step` → `debug_detach` |
| Không biết lỗi/message phát sinh ở dòng nào | `debug_break_on(message_id=… / exception=…)` → `debug_listen` → chạy → `debug_attach` → `debug_stack` |
| Biến bị đổi giá trị ở đâu | dừng ở breakpoint → `debug_watchpoint(variable=…)` → `debug_step("stepContinue")` |
| Chuẩn bị tham số cho job class | `get_job_catalog(class)` → `run_http` GET/POST job service |
| On-premise đọc table, Cloud phải đọc CDS nào | `api_release_state(objects=["TABL MARA", …])` → dòng `successors:` — xem [Tìm CDS thay cho table](#tìm-cds-thay-cho-table-on-premise--cloud) |
| Tạo và publish service OData | `create_object` SRVD → `create_object` SRVB → `publish_service_binding` → `run_http` GET `$metadata` |
| Debug API do hệ thống ngoài gọi (communication user) | `debug_user` = CC… user → `debug_set_breakpoint` → `debug_listen` → gọi API từ ngoài, chạy nền → `debug_poll` → `debug_attach` → … → `debug_detach` |

### 1. Hệ thống và kết nối

#### `list_systems` [core]
Liệt kê các system đã cấu hình (tên, URL, client, kiểu auth). Gọi đầu tiên để
biết tên `system`. Có dòng `WARNING: server code changed …` ở cuối nghĩa là
server đang chạy code cũ — restart `run.bat` trước khi tin output của tool.

#### `check_connection` [core]
Thử kết nối mọi system (giống nút Test trên web admin): có vào được ADT không,
đăng nhập bằng user nào. Dùng khi nghi cookie hết hạn hoặc sai cấu hình.
System hết phiên mà có lưu `username`/`password` thì được đăng nhập lại trước
khi báo, nên ❌ nghĩa là thật sự không vào được.

#### Phiên SAP hết hạn: server tự đăng nhập lại
Không có tool refresh riêng. System `auth: cookie` có lưu `username`/
`password` được đăng nhập lại headless **tự động, không báo gì**:
- system rảnh quá 5 phút thì kiểm tra phiên trước khi gọi tool, hết hạn thì
  đăng nhập lại;
- tool nào vẫn trả `session expired` thì đăng nhập lại rồi gọi lại **một
  lần**. Request bị đẩy sang trang login là chưa tới SAP, nên gọi lại an toàn,
  kể cả với tool ghi;
- kênh debug và `run_class` / `run_http` cũng vậy: kênh hết hạn thì đăng nhập
  lại và chạy lại một lần. Riêng phiên debug đang attach mất theo cookie —
  `debug_listen` lại từ đầu.

Chỉ thấy lỗi khi không tự đăng nhập được: system không lưu mật khẩu (lỗi kèm
dòng *log in again from the web admin*) hoặc đăng nhập lỗi (*auto refresh
failed: …*). Khi đó đăng nhập lại bằng nút Refresh / Login trên web admin.

#### `find_user`
`find_user(system, query="", max_results=20)` — tìm user theo mã hoặc tên,
không phân biệt hoa thường và dấu (`"nhat"` ra `Pham Dang Nhat`). Dùng để lấy
mã `CB…` cho `debug_user`, hoặc biết một mã trong `get_object_info` /
`list_transports` là ai. Endpoint `system/users` của SAP chỉ tìm được theo mã,
nên tool đọc cả danh sách user một lần (VNEXT: 63 user) rồi lọc; danh sách giữ
tới khi restart server.
```
find_user("VNEXT-080", "nhat")
  CB9980000020  Pham Dang Nhat
  CC0000000021  User API NhatPD
```

### 2. Tìm kiếm và điều hướng

#### `search_objects` [core]
`search_objects(system, query, max_results=20, object_type="", user="",
released=False)` — tìm object theo tên, có `*`. Trả `TYPE NAME — mô tả [uri]`;
`uri` dùng cho `get_source_by_uri`, `find_references`.
- `object_type`: chỉ một loại (`CLAS`, `DDLS`, `BDEF`…).
- `user`: object do user đó phụ trách (mã `CB…`).
- `released=True`: chỉ object đã release theo **contract bất kỳ** — kể cả C0
  (chỉ extend) và contract chỉ cho key user. Lọc thô để thu hẹp danh sách;
  dùng được trong code hay không thì xác nhận bằng `api_release_state` (cần
  C1). Đo trên VNEXT: `C_SALESORDERMANAGE` (chỉ C0) vẫn có trong kết quả.

Dòng STOB trùng tên một DDLS bị ẩn; tên khớp đúng (bỏ `*`) lên đầu.

SAP không lọc theo package (tham số `packageName` bị bỏ qua trên VNEXT); dùng
`list_package`.
```
search_objects("HAX-100", "*MF901_01_VN*")
search_objects("VNEXT-080", "I_COUNTRY*", object_type="DDLS", released=True)
```

#### `list_package` [core]
`list_package(system, package, recursive=False, max_results=300)` — object và
package con trong một package. Package không tồn tại là lỗi; package rỗng thì
báo rỗng. Không kèm mô tả: trường mô tả SAP trả trong danh sách này sai (đo
trên VNEXT: phần lớn rỗng, số còn lại là text của object khác). Cần mô tả thì
`get_object_info(objects=[…])`, 50 object một lần.

#### `get_object_info` [core]
`get_object_info(system, object_type, name)` — package, mô tả, active/inactive,
lần sửa cuối (giờ + user, kèm tên người), transport object đang nằm (số, trạng
thái, owner, mô tả), từng include của CLAS. Không trả source.
`hashes=True` thêm hash từng phần (so được với file `to_file`).
`objects=[{"type":"CLAS","name":"ZCL_A"}, …]` (tối đa 50) để kiểm tra nhiều
tên một lúc, ví dụ tên nào đã tồn tại.

#### `find_references` [core]
`find_references(system, object_uri, line=0, column=0)` — where-used.
`object_uri` lấy từ `search_objects`/`list_package`; truyền `line`+`column`
để tìm chỗ dùng một symbol ở vị trí đó. Package (DEVC) trong cây kết quả bị
bỏ; chính object đó cũng bị bỏ khi tìm cả object (không có `line`).
```
find_references("HAX-100", "/sap/bc/adt/oo/interfaces/if_apj_rt_run")   # mọi job class
```
`snippets=True`: trả luôn dòng code ở từng chỗ dùng thay cho danh sách object,
dạng `NAME[include]:dòng: code`; trong một method thì dòng đếm từ câu `METHOD`
(= dòng 1). Đỡ phải đọc source từng chỗ.
```
find_references("VNEXT-080", "/sap/bc/adt/oo/classes/zcl_mcp_wt_01/source/main",
                line=4, column=12, snippets=True)
  ZCL_MCP_WT_01[testclasses]:10: cl_abap_unit_assert=>assert_equals( act = NEW zcl_mcp_wt_01( )->triple( 7 ) exp = 21 ).
  ZCL_MCP_WT_01[method IF_OO_ADT_CLASSRUN~MAIN]:3: out->write( |triple(7) = { triple( 7 ) }| ).
```

#### `find_definition`
`find_definition(system, object_type, name, line, symbol="", column=-1,
include="", implementation=False)` — go to definition: một tên tại vị trí trong
source được khai báo ở đâu, câu khai báo, và signature (tham số, kiểu,
visibility). Chỉ vị trí bằng `line` + `symbol="lv_total"` (tên có trên dòng
đó; tên xuất hiện nhiều lần thì server thử lần lượt, kể cả khi lần đầu nằm
trong string template) hoặc `line` + `column` (tính từ 0). `include` cho code
trong include của class (RAP handler: `implementations`). `implementation=True`
trả về khối `METHOD` thay cho khai báo. Nhảy được sang object khác, kể cả
interface chuẩn SAP.
```
find_definition("VNEXT-080", "CLAS", "ZCL_MCP_WT_01", line=13, symbol="write")
  definition: /sap/bc/adt/oo/interfaces/if_oo_adt_classrun_out/source/main#start=12,10
     12    methods write
     13      importing data          type any
     ...
  WRITE (INTF/IO) level=instance visibility=public
    importing DATA TYPE ANY
    importing NAME TYPE STRING optional
```

#### `cds_dependencies`
`cds_dependencies(system, ddls_name, tree=False)` — các nguồn phía trên của một
CDS view (FROM / JOIN / ASSOCIATION / COMPOSITION), đọc từ source. Phía dưới
(ai dùng view này) thì dùng `find_references`.

`tree=True`: cây phụ thuộc SQL đầy đủ do SAP tính (Dependency Analyzer của
Eclipse), mọi tầng xuống tới bảng, kèm loại từng node. Chỉ có FROM/JOIN, không
có association. Node lặp lại chỉ ghi `[see above]`; tối đa 300 dòng.
```
cds_dependencies("VNEXT-080", "I_COUNTRY", tree=True)
  I_Country (CDS_VIEW)
    FROM T005 (TABLE)
```

#### `get_context` [core]
`get_context(system, object_type, name, depth=1)` — source đầy đủ của object
kèm phụ thuộc đã nén: DDLS đệ quy theo `depth`; BDEF kèm CDS và class
implementation; CLAS kèm superclass và interface; behavior pool (`FOR BEHAVIOR
OF`) kèm BDEF và outline các handler trong local include. Object Z được mở ra,
object chuẩn SAP chỉ liệt kê tên.

#### `api_release_state`
`api_release_state(system, object_type, name)` — object có được dùng trong
code ABAP Cloud không, kèm trạng thái từng contract (C0–C2). Chỉ **C1 released
với `cloud=yes`** mới tính là dùng được. C0 chỉ cho extend (thêm field,
implement BAdI); contract chỉ có `keyUser=yes` dành cho key user app. Hai
trường hợp đó báo `NOT released for use in ABAP Cloud code` kèm ghi chú
`C0: extend only` / `C1: key user apps only`. Object chưa release kèm danh
sách object thay thế. Nhiều object: `objects=[…]` (tối đa 50), mỗi object một
dòng. Tên không tồn tại báo `not found` (SAP trả "không có contract" cho cả
trường hợp này nên tool kiểm thêm object có tồn tại không).
```
api_release_state("VNEXT-080", objects=["DDLS I_SALESORDER", "DDLS C_SALESORDERMANAGE", "DDLS C_SALESORDERQUERY"])
  I_SALESORDER DDLS RELEASED C1
  C_SALESORDERMANAGE DDLS NOT RELEASED (state: NOT_RELEASED,RELEASED) — C0: extend only
  C_SALESORDERQUERY DDLS NOT RELEASED (state: NOT_RELEASED,RELEASED) — C1: key user apps only
```
Table chưa release thường có **successor** — CDS SAP chỉ định để dùng thay
trên Cloud (MARA → I_PRODUCT). Xem [Tìm CDS thay cho table](#tìm-cds-thay-cho-table-on-premise--cloud).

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
  `objects` nhận `"DDLS ZI_X"` hoặc `"DDLS:ZI_X"`.
- Server chạy `ADT_MCP_FILES=off` (đặt ở máy khác) từ chối `to_file`/`to_dir`:
  file sẽ nằm trên server chứ không phải máy bạn. Lấy source inline rồi tự ghi.
- Source trả về luôn xuống dòng LF (SAP có lúc gửi CRLF).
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
nếu có source không đọc được. Chỉ quét type có source (CLAS, INTF, PROG, INCL,
FUGR, DDLS, DDLX, DCLS, BDEF, SRVD, TABL, VIEW, STRU, MSAG); SRVB, SUSH, SICF,
SIA*, WAPA, TTYP… được bỏ qua, không tính là "không đọc được".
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
`include` giống lúc gọi `get_revisions`; bỏ trống thì đọc từ `version_uri`
(`…/includes/testclasses/versions/…`).

### 5. Kiểm tra và test

#### `syntax_check` [core]
`syntax_check(system, object_type, name, source=None)` — check cú pháp, trả lỗi
+ warning. Truyền `source` để check code **chưa ghi** lên SAP; bỏ trống thì
check bản active. Mỗi dòng ghi chỗ lỗi dạng `E ZCL_X[testclasses]:19: …`: check
một CLAS còn báo lỗi ở các include đang lưu trên SAP, số dòng là của include đó
(`run_atc` ghi giống vậy).

#### `run_unit_tests` [core]
`run_unit_tests(system, object_type, name, test_class, method, timeout=300)` —
chạy ABAP Unit (CLAS/PROG/FUGR), trả pass/fail từng method. CLAS lọc được theo
`test_class` / `method` (tên, `*` `?`, hoặc danh sách cách nhau dấu phẩy);
chỉ method khai báo `FOR TESTING` được tính, method helper thì không.
Xem [Object info and unit test filters](#object-info-and-unit-test-filters).

#### `pretty_print`
`pretty_print(system, source)` — format source theo cài đặt pretty printer của
system. Không ghi gì.

#### `run_atc`
`run_atc(system, object_type, name | objects=[…] | package=, variant="",
max_findings=100, timeout=300)` — chạy ATC (ABAP Test Cockpit), trả finding
theo mức ưu tiên: `P2 BDEF ZI_X:1  check: message`. `variant` trống = check
variant của system (ABAP Cloud: `ABAP_CLOUD_DEVELOPMENT_DEFAULT`). Không sửa
code; SAP chỉ lưu kết quả run. Đo trên VNEXT: package `ZRAP_SE16N` 19 giây;
`ZVNEXT_003` quá 300 giây — package lớn thì truyền `objects` hoặc tăng
`timeout`.
```
run_atc("VNEXT-080", package="ZRAP_SE16N")
  ATC ABAP_CLOUD_DEVELOPMENT_DEFAULT: 6 finding(s) (priority 1,2,3 = 0,3,3)
  P2 BDEF ZI_SE16N_01:1  Extended Program Check (SLIN): Syntax check warning. Class "ZBP_I_SE16N_01" does not exist. …
```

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

#### `sql_trace`
`sql_trace(system, action="status" | "on" | "off", user="")` — bật/tắt ST05
SQL trace cho một user (mặc định user ABAP của bạn). ADT chỉ bật/tắt được;
bản ghi xem trong app Fiori **SQL Trace Analysis** — reply có sẵn link. Nhớ
`off` khi xong.

#### `crosstrace_start` / `crosstrace_read` / `crosstrace_stop` (đang ẩn)
Không được đăng ký (`HIDDEN_TOOLS` trong `server.py`) vì trên VNEXT chỉ ra
0 record, agent gọi chỉ phí lượt. Code còn nguyên để bật lại. ABAP Cross Trace: ghi lại các request của một user qua RAP runtime, SADL,
Gateway… **không cần breakpoint**, request chạy bình thường (Fiori không bị
treo).
- `crosstrace_start(system, components=…, request_type="", user="", level=2,
  max_traces=3, expires_minutes=60)` — `components` là danh sách component lá,
  cách nhau dấu phẩy. Mặc định: `SAP.BC.BEHV.CORE`, `SAP.BC.BEHV.DVM`
  (determination/validation), `SAP.BC.SADL.RUNTIME`,
  `SAP.BC.RAP.SRV.DSP.RUNTIME`, `SAP.GW.SERVER`. Component nhóm như `SAP.`
  không ghi gì. `request_type`: `4` OData V4, `O` V2, `U` URL, `B` batch job,
  trống = mọi loại. `level` 1 Essential … 4 Verbose. `user` có thể là CC… user.
- `crosstrace_read(system)` — các activation và trace của user (mới nhất cuối);
  `crosstrace_read(system, trace_id=…)` — request và các record.
- `crosstrace_stop(system, activation_id="")` — xoá activation (bỏ trống = mọi
  activation bạn tạo). Trace đã ghi vẫn đọc được tới khi SAP tự xoá (7 ngày).

Đo trên VNEXT: với các request OData GET và `run_class`, trace chỉ có header
(URL, transaction id), **0 record**, kể cả khi bật level 4. Request ADT
(`run_class`) không sinh trace. Chưa thử được request ghi (POST/Activate) vì
chúng đổi dữ liệu thật.

#### `list_dumps`
`list_dumps(system, from_date="", to_date="", max_dumps=50)` — dump ST22 mới
nhất trước, mỗi dump kèm `id` ngắn. Lọc ngày dạng `yyyyMMddHHmmss`.

#### `get_dump`
`get_dump(system, dump_uri)` — nội dung dump: phân tích lỗi, đoạn source, call
stack. `dump_uri` nhận `id` từ `list_dumps` hoặc uri đầy đủ.

#### `list_feeds`
`list_feeds(system)` — các feed giám sát hệ thống có (Gateway Error Log, System
Messages, Runtime Errors, ATC…) kèm alias cho `read_feed`.

#### `read_feed`
`read_feed(system, feed, from_date, to_date, user, object, max=50, entry=0)` —
đọc một feed. `feed` là alias (`gateway_log` / `system_messages` / `dumps` /
`event_log` / `uri_errors` / `atc` / `contract_violations`) hoặc một phần tiêu
đề. Ngày dạng `yyyy-mm-dd`. Lỗi OData thường nằm ở `gateway_log`. Danh sách
đánh số; `entry=N` trả toàn văn entry thứ N (cùng bộ lọc).

### 8. Transport

#### `list_transports`
`list_transports(system)` — các transport đang mở của user: số, loại, trạng
thái, mô tả. Số này truyền vào `transport` của tool ghi. Request của user khác
trong cấu hình tìm kiếm bị bỏ.
Tool đọc theo cấu hình tìm kiếm Transport Organizer của user (Eclipse tạo khi
mở view Transport Organizer lần đầu); không có cấu hình thì SAP trả danh sách
rỗng dù đang có request mở. Trên S/4HANA Cloud, request tên
`変更記録の生成済依頼` là request SAP tự sinh khi ghi object (change recording).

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
luôn. SRVB cần `service_definition` (OData V4: `binding_version="V4"`), sau đó
`publish_service_binding`. Dòng cuối là `RESULT_JSON`; `status` = `created`
khi không có `source` (chưa activate gì), `activated` /
`activated_with_warnings` / `error` khi có.

Không truyền `transport` thì tool hỏi SAP trước (`cts/transportchecks`, giống
hộp chọn request của Eclipse): object đã nằm trong request nào thì dùng request
đó; package có change recording thì **dừng, không tạo gì** và trả về các
request đang mở dùng được để chọn.

Trên S/4HANA Cloud (đã gặp trên VNEXT-080):
- **Luôn truyền `transport`** khi package có change recording (ví dụ
  `ZVNEXT_003`, kể cả package nằm dưới `ZLOCAL`). Thiếu nó, SAP tự sinh một
  request rồi dump `CX_OO_SOURCE_SAVE_FAILURE` (HTTP 500), để lại object
  inactive nằm trong request đó. Lấy số request bằng `list_transports`.
- `$TMP` không dùng được: chỉ nhận Standard ABAP, user cloud không có quyền
  (HTTP 403, `S_ABPLNGVS`).
- Structure package (ví dụ `ZLOCAL`) không chứa object được; dùng package con.

#### `update_source` [core] [ghi]
`update_source(system, object_type, name, source, transport, activate=True)` —
ghi đè source rồi activate. `activate=False` để activate sau (nhiều object một
lần bằng `activate`). Dòng cuối là `RESULT_JSON`. Không truyền `transport` thì
ghi vào request object đang nằm (SAP trả số này khi lock object).
`update_class_include` cũng vậy.

#### `update_class_include` [core] [ghi]
`update_class_include(system, class_name, include, source, transport,
activate=True)` — ghi một include của class (`main` / `definitions` /
`implementations` / `macros` / `testclasses`). Sửa logic RAP handler thì ghi
`implementations`. Include chưa tồn tại (ví dụ `testclasses`) được tạo trước.

#### `activate` [core] [ghi]
`activate(system, object_type, name)` — activate một object. Nhiều object phụ
thuộc nhau thì activate chung một lần: `objects=[…]` (tối đa 50).

Activate chạy nền như Eclipse (`activation/runs`): bắt đầu run, chờ kiểu long
polling, rồi đọc kết quả. Activate lâu vẫn trả đúng lỗi/warning thay vì chỉ
đoán theo danh sách inactive. System không có `activation/runs` thì tự quay về
activate trong một request (cách cũ, timeout 120 giây rồi kiểm tra danh sách
inactive).

#### `publish_service_binding` [ghi]
`publish_service_binding(system, name, unpublish=False)` — publish (hoặc
`unpublish=True`: unpublish) service binding OData V2/V4, như nút Publish /
Unpublish của Eclipse. Đọc SRVB để lấy tên service + version, rồi gọi
`businessservices/odatav2|odatav4/publishjobs` (`unpublishjobs`). SRVB đã ở
trạng thái đó thì báo và không làm gì. Kiểm tra `write_packages` theo package
của SRVB. Publish xong trả luôn URL service.

Đo trên VNEXT (`ZSB_U4_DEMO_01`, OData V4): publish và unpublish mỗi lần
**~130 giây**; sau khi publish, service còn trả 403 (UCON) thêm khoảng 30–60
giây rồi mới gọi được. Trong lúc SAP chưa xong hẳn, unpublish bị từ chối với
lỗi *Error while creating service interface …_G4BA* — đợi vài phút rồi thử
lại. Request quá 300 giây thì tool đọc lại trạng thái SRVB để kết luận.
```
publish_service_binding("VNEXT-080", "ZSB_U4_DEMO_01")
  OK: published ZSB_U4_DEMO_01 0001 (odatav4, SRVB ZSB_U4_DEMO_01) — ZSB_U4_DEMO_01 published locally
  service URL: /sap/opu/odata4/sap/zsb_u4_demo_01/srvd/sap/zsb_u4_demo_01/0001/ (answers about a minute after publishing)
```

#### `push_local` [core] [ghi]
`push_local(system, dir, mode, phase | objects)` — đẩy một thư mục case
(`manifest.json` + file source) lên SAP theo mode `status` / `sync` / `check` /
`activate` / `deploy` / `accept_sap`. Chặn ghi đè thay đổi của người khác trên
SAP. Xem [Pushing a local case folder](#pushing-a-local-case-folder).
Không dùng được trên server `ADT_MCP_FILES=off`: thư mục case phải nằm cùng
máy với server. Khi đó dùng `create_object` / `update_source` /
`update_class_include` (`activate=false`) từng object → `syntax_check` →
`activate`, hoặc chạy adt-mcp trên máy mình.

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
- Đặt nhiều breakpoint được: SAP thay cả bộ mỗi lần đặt, nên server gửi lại
  các breakpoint đã đặt trước, và báo `armed on …: N breakpoint(s)`. Đi từ
  breakpoint này sang breakpoint sau bằng `debug_step(stepContinue)` (đã test
  trên MTC-100: dừng ở 9350 rồi 14542 trong cùng một request).
- Mọi breakpoint thuộc **một** user (user lúc đặt). Đổi `debug_user` khi còn
  breakpoint thì bị từ chối — gọi `debug_clear_breakpoints` trước. Xoá luôn
  dùng user lúc đặt.
```
debug_set_breakpoint("HAX-100", "CLAS", "ZBP_I_MF901_01_VN",
                     include="implementations", statement="CHECK ldt_create IS NOT INITIAL")
debug_set_breakpoint("HAX-100", "CLAS", "ZCL_MF901_01_VN", line=1440,
                     condition="lds_head-tempdocno = '2'")
```

#### `debug_break_on`
`debug_break_on(system, statement="" | exception="" | message_id="",
message_number="", message_type="E")` — dừng ở bất cứ đâu một câu lệnh chạy,
một exception được raise, hoặc một message được gửi; không cần biết dòng.
Truyền đúng **một** trong ba:
- `statement="COMMIT ENTITIES"` — tên câu lệnh ABAP như Eclipse liệt kê:
  `MESSAGE`, `RAISE EXCEPTION`, `MODIFY ENTITIES`, `CALL FUNCTION`, `ROLLBACK
  ENTITIES`…
- `exception="CX_SY_ZERODIVIDE"`.
- `message_id="ZRAP_COM_99"` (`message_number` trống = mọi số; `message_type`
  E/W/I/S/A/X) — tìm chỗ sinh ra một message lỗi trên Fiori.

**Áp dụng cho mọi request của debug user**, kể cả code chuẩn SAP và Eclipse của
bạn. Trên VNEXT, breakpoint `statement="MESSAGE INTO"` dừng ngay trong một
request ADT khác (`CE_VFS_FACET`) trước khi tới code cần debug. Chọn câu lệnh
hiếm, listen ngắn, và `debug_clear_breakpoints` ngay sau đó. Luồng giống
`debug_set_breakpoint`.
```
debug_break_on("VNEXT-080", exception="CX_SY_ZERODIVIDE")   → run_class … caught at line 21
debug_break_on("VNEXT-080", message_id="ZRAP_COM_VNEXT_012") → caught at the MESSAGE, line 24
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
không có lệnh liệt kê biến trong scope. Tên không có giá trị trả về được liệt
kê ở dòng `not found (not in scope at this line?)`. Hỗ trợ đường dẫn:
- `LDS_HEADER-FILENAME` (field), `LDT_ROWS` (bảng → số dòng × cột),
  `LDT_CREATE[1]-%TARGET` (dòng thứ n),
- `LO->ATTR`, `LO->IF_X~ATTR` (thuộc tính object, kể cả qua interface).
```
debug_variables("HAX-100", ["LDS_REPORTED-PURCHASEORDERITEM[1]-%MSG->IF_T100_MESSAGE~T100KEY-MSGID",
                            "LDS_REPORTED-PURCHASEORDERITEM[1]-%MSG->IF_T100_DYN_MSG~MSGV1"])
```

#### `debug_watchpoint`
`debug_watchpoint(system, variable="", condition="")` — khi đang attach: dừng
khi một biến đổi giá trị. `variable="LV_TOTAL"` đặt watchpoint (`condition` là
biểu thức ABAP tuỳ chọn, ví dụ `"lv_total > 20"`), rồi
`debug_step("stepContinue")` dừng ngay sau mỗi lần biến đổi. Bỏ trống
`variable` để xem các watchpoint kèm giá trị cũ/mới. Watchpoint mất khi phiên
debug kết thúc.
```
debug_watchpoint("VNEXT-080", variable="lv_count")
  watchpoint 1: LV_COUNT (local, IF_OO_ADT_CLASSRUN~MAIN)  old=0 current=0
debug_step("VNEXT-080", "stepContinue")     → dừng ở dòng sau lệnh đổi, lv_count = 10
debug_watchpoint("VNEXT-080")                → old=10 current=20 (sau lần continue thứ hai)
```

#### `debug_step`
`debug_step(system, step_type="stepOver", target_uri="")` — `stepInto` /
`stepOver` / `stepReturn` / `stepContinue` / `stepRunToLine` / `stepJumpToLine`;
trả chỗ dừng mới (frame đầu) và lý do khi biết: biến có watchpoint đổi giá trị
(`reason: watchpoint LV_TOTAL 6→10` sau `stepContinue`/`stepRunToLine`/
`stepReturn`; sau `stepOver`/`stepInto` ghi `changed:`), breakpoint SAP báo,
hoặc `stopped before target line N` khi `stepRunToLine` dừng sớm. Cả stack:
`debug_stack`. Hai kiểu sau cần `target_uri`:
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
- Trả `HTTP <status> <content-type>` + body, kể cả khi lỗi 4xx/5xx. Body cắt
  ở `max_chars` (mặc định 20000; `$metadata` lớn cần khoảng 60000).
- CSRF token tự xử lý. `headers` thêm được `If-Match`, `Content-Disposition`…
  (không đặt được `Cookie`, `Authorization`, `X-CSRF-Token`).
- `body_base64` để gửi file nhị phân (XLSX…).
- **Mọi method khác GET đều thay đổi dữ liệu thật.** Khi chỉ cần kiểm tra,
  dùng GET.
- `api=True` gửi tới `api_url` (host `-api`) bằng basic auth
  `api_username`/`api_password` (communication user) — dùng cho SOAP/OData
  inbound của communication arrangement. Điền `api_username`/`api_password`
  trong web admin (nút Edit) hoặc `systems.json`. `api_url` để trống thì trên
  S/4HANA Cloud tự lấy host hệ thống + `-api` (`my421378.s4hana.cloud.sap` →
  `my421378-api.s4hana.cloud.sap`); chỉ on-premise mới phải điền. Chạy inline với CC… user của communication
  user: breakpoint chỉ bắt được khi `debug_user` là CC… user đó, và dừng ở
  breakpoint thì call này treo — debug theo mục "Debug request của
  communication user" bên dưới.
- `api=True` + GET OData chuẩn (ví dụ `API_BUSINESS_PARTNER`) đọc được field
  mà CDS chặn khi dùng `data_preview` ("element … not permitted"), ví dụ
  ngày hiệu lực của role/địa chỉ BP:
  `GET /sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartnerRole?$filter=BusinessPartner eq 'X'&$format=json`.

```
run_http("MTC-100", "POST", "/sap/bc/srt/scs_ext/sap/businesspartnersuitebulkreplic",
         body="<soap:Envelope …>", content_type="text/xml; charset=utf-8",
         headers={"SOAPAction": "http://sap.com/xi/…/BusinessPartnerSUITEBulkReplicateRequest_InRequest"},
         api=True)                               # → HTTP 202 (empty body)
```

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

#### `get_job_catalog`
Chỉ đọc, không cần `allow_debug`.
`get_job_catalog(system, name)` — catalog application job (SAJC) của một job
class, catalog hoặc template (SAJT): tên class, từng tham số kèm mô tả và giá
trị mặc định trong template — biết điền gì vào JSON trước khi `run_http` POST
job class. Tra bằng tên class: server tìm catalog trong package của class (nơi
SAP tạo nó). Tra bằng tên catalog: không kèm giá trị mặc định của template.
```
get_job_catalog("VNEXT-080", "ZCJ_MI911_01")
  SAJC ZJC_MI911_01 — ZJC_MI911_01
    class: ZCJ_MI911_01
    template: ZJT_MI911_01
    parameters (name, title, template default):
      P_DATE         Planned Goods Issue Date  = ''
      S_VBELN        Delivery Document  = []
  → run_http GET /sap/bc/http/sap/zsrv_adt_plugin_exec_jobclass?classname=ZCJ_MI911_01 returns the JSON to fill
```

Code chạy qua bgPF hoặc `cl_abap_parallel` vẫn bắt được: đặt breakpoint trong
code đó, `debug_listen`, gửi request kích hoạt (ví dụ `Activate`), rồi
`debug_poll` đến khi `caught`. Mỗi lần chỉ giữ một debuggee.

#### Debug request của communication user (gọi từ ngoài)

Request vào host `-api` chạy với CC… user của communication user (APIUSER →
`CC0000000002`), không phải user của bạn. Đã test trên MTC-100 bằng GET
`API_BUSINESS_PARTNER` — breakpoint trong code chuẩn SAP vẫn đặt được:

1. `debug_user` = CC… user (web admin hoặc `systems.json`).
2. `debug_set_breakpoint("MTC-100", "CLAS", "CL_API_BUSINESS_PARTNE_DPC", line=9350)`
   — dòng executable đầu của `GET_ENTITYSET`. Thêm `line=14542`
   (`A_BUSINESSPARTNE_GET_ENTITYSET`) nếu muốn dừng tiếp ở đó.
3. `debug_listen("MTC-100", seconds=300)`.
4. Gửi request **từ ngoài, chạy nền** — không dùng `run_http(api=True)`: nó
   chạy inline, dừng ở breakpoint thì call treo, không gọi được `debug_attach`.
   ```
   httpx.get(api_url + "/sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartner?$top=1",
             params={"sap-client": "100"}, auth=(api_username, api_password))
   ```
5. `debug_poll` → `caught … user CC0000000002` → `debug_attach` →
   `debug_stack` / `debug_variables(["sy-uname", "iv_entity_set_name"])` /
   `debug_step` (`stepContinue` sang breakpoint kế).
6. `debug_detach` → request chạy tiếp (HTTP 200) → `debug_clear_breakpoints`.

Tìm API communication user GET được: gọi `run_http(…, api=True)` khi **chưa**
đặt breakpoint. 403 `/IWBEP/CM_V4_COS/011` = service không nằm trong
arrangement (ví dụ UI service `ZUI_*_O4`).

## Kiểm thử toàn bộ tool trên một system

Thứ tự đã dùng để test cả 62 tool trên VNEXT-080: đọc trước, ghi sau, ghi
chỉ vào object test riêng. Object tạo ra không xoá được bằng tool — xoá bằng
Eclipse sau khi test.

1. **Kết nối:** `list_systems` → `check_connection`.
2. **Tìm và đọc (không ghi gì):** `search_objects`, `list_package`,
   `get_object_info` (thêm `objects=[…]`, `hashes=True`), `find_references`,
   `cds_dependencies`, `get_context`, `api_release_state`, `get_source` (các
   dạng `start_line`, `section="public"`, `to_file`, `objects`+`to_dir`,
   `MSAG`), `get_source_by_uri`, `get_object_structure`,
   `get_class_method_source`, `get_class_include`, `grep_package`,
   `get_package_source`, `get_revisions` → `get_revision_source` →
   `compare_source`, `syntax_check` (cả `source=` có lỗi cố ý),
   `run_unit_tests`, `pretty_print`, `data_preview`, `data_preview_batch`,
   `list_dumps` → `get_dump`, `list_feeds` → `read_feed`, `list_transports`,
   `find_references(snippets=True)`, `find_definition` (biến local, method
   cùng class, method của interface chuẩn), `run_atc` (vài object, rồi một
   package nhỏ), `get_job_catalog` (theo class, template, catalog).
3. **Ghi trong package dev có transport:** `create_object` (có `transport`) →
   `update_source(activate=False)` → `activate` → `update_class_include`
   (`testclasses`) → `run_unit_tests`. `push_local`: `status` → `sync` →
   `activate` → `deploy`; sửa object trên SAP để thấy `sap_changed` và `sync`
   từ chối, rồi `accept_sap` → `sync`. `clone_package` chạy `dry_run=True`.
4. **Debug:** `debug_set_breakpoint` (một cái có `condition`) →
   `debug_listen` → `run_class` → `debug_poll` → `debug_attach` →
   `debug_stack` / `debug_variables` / `debug_step` (`stepOver`,
   `stepContinue`) → `debug_detach` (trả output) → `debug_clear_breakpoints`.
   Sau đó `debug_break_on` với `exception=` và `message_id=` trên một class
   test có `1 / 0` và `MESSAGE … INTO`; `debug_watchpoint` trên một biến đổi
   trong vòng `DO`.
5. **Trace:** `trace_start(max_executions=1)` → chạy nghiệp vụ → `trace_list`
   → `trace_analyze`. Trace chỉ bắt request của chính user đang đăng nhập
   (`traceUser`), không bắt request login hay của người khác. `sql_trace` on → off (nhớ tắt).
6. **`run_http`:** chỉ GET (job class:
   `/sap/bc/http/sap/zsrv_adt_plugin_exec_jobclass?classname=…`). `api=True`
   trả 401 nghĩa là `api_username`/`api_password` sai.

Claude Code ở auto mode có thể chặn `run_class` / `trace_start` ("Modify
Shared Resources"); cho phép hai tool đó trong settings trước khi test.

## Tìm CDS thay cho table (on-premise → Cloud)

Code on-premise hay `SELECT` thẳng từ table chuẩn (MARA, VBAK, BKPF…). ABAP
Cloud không cho đọc các table đó; phải đọc CDS đã release **C1**. SAP ghi sẵn
CDS thay thế (*successor*) trong API release state của table, nên không phải
đoán.

**Bước 1 — hỏi successor của mọi table trong code, một lần gọi (tối đa 50):**
```
api_release_state("VNEXT-080", objects=["TABL MARA", "TABL VBAK", "TABL BKPF", "TABL MAKT"])
  MARA TABL NOT RELEASED (state: NOT_RELEASED,NOT_TO_BE_RELEASED)
    successors: I_PRODUCT, I_PRODUCTPROCUREMENT, I_PRODUCTQM, I_PRODUCTSALES, I_PRODUCTSTORAGE_2
  VBAK TABL NOT RELEASED (state: NOT_RELEASED,NOT_TO_BE_RELEASED)
    successors: I_SALESDOCUMENT
  BKPF TABL NOT RELEASED (state: NOT_RELEASED,NOT_TO_BE_RELEASED)
    successors: I_JOURNALENTRY
  MAKT TABL NOT RELEASED (state: NOT_RELEASED)
```

Kết quả đo trên VNEXT-080:

| Table on-premise | CDS trên Cloud (successor) |
| --- | --- |
| MARA | I_PRODUCT, I_PRODUCTSALES, I_PRODUCTPROCUREMENT, I_PRODUCTQM, I_PRODUCTSTORAGE_2 |
| MARC | I_PRODUCTPLANTBASIC, I_PRODUCTPLANTSALES, I_PRODUCTPLANTPROCUREMENT, … |
| VBAK / VBAP | I_SALESDOCUMENT / I_SALESDOCUMENTITEM |
| LIKP | I_DELIVERYDOCUMENT |
| KNA1 / LFA1 | I_CUSTOMER / I_SUPPLIER |
| BKPF / BSEG | I_JOURNALENTRY / I_OPERATIONALACCTGDOCITEM |
| ACDOCA | I_JOURNALENTRYITEM, I_GLACCOUNTLINEITEM, I_GLACCOUNTLINEITEMRAWDATA |
| EKKO / EKPO | I_PURCHASEORDERAPI01 / I_PURCHASEORDERITEMAPI01 |
| T001 / T005 | I_COMPANYCODE / I_COUNTRY |
| MAKT, USR02 | (không có successor — xem bước 2) |

Một table có nhiều successor (MARA, MARC) là vì dữ liệu được tách theo
nghiệp vụ: chọn CDS chứa field cần dùng (dữ liệu bán hàng → I_PRODUCTSALES).

**Bước 2 — table không có successor:** where-used của table trên Cloud không
liệt kê CDS (MAKT: 1327 chỗ dùng, không có CDS nào), nên tìm theo tên nghiệp
vụ rồi xác nhận CDS đó đọc từ table:
```
search_objects("VNEXT-080", "I_PRODUCTDESC*", object_type="DDLS", released=True)
  → I_PRODUCTDESCRIPTION, I_PRODUCTDESCRIPTION_2, I_PRODUCTDESCRIPTIONTP_2
cds_dependencies("VNEXT-080", "I_PRODUCTDESCRIPTION", tree=True)
  I_ProductDescription (CDS_VIEW) [DCL]
    FROM MAKT (TABLE)
    LEFT_OUTER_JOIN I_Language (CDS_VIEW)
      FROM T002 (TABLE)
```

**Bước 3 — chốt CDS dùng được:** `api_release_state(objects=[…DDLS…])` phải
ra `RELEASED C1`. Filter `released=True` của `search_objects` gồm cả C0 (chỉ
extend) và contract chỉ cho key user, nên không đủ để kết luận.

**Bước 4 — map field:** tên field CDS khác tên field table. Đọc source CDS
(`get_source(…, to_file=…)` vì CDS chuẩn thường dài) và tìm
`<table>.<field> as`:
```
mara.matnr  → Product            (I_PRODUCT)
mara.mtart  → ProductType        (I_PRODUCT)
makt.maktx  → ProductDescription (I_PRODUCTDESCRIPTION)
```
Successor có thể đọc qua một CDS khác chứ không thẳng từ table (vd
I_SALESDOCUMENT không có dòng `vbak.vbeln as`): dùng
`cds_dependencies(tree=True)` để lần xuống tới table, rồi map theo CDS ở giữa.
`[DCL]` trong cây nghĩa là CDS có access control — kết quả đọc được phụ thuộc
quyền của user.

Không có phiên SAP: MCP `sap-docs` (`sap_get_object_details`) đọc cùng dữ liệu
successor từ Cloudification Repository của SAP.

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
  C_X DDLS NOT RELEASED (state: NOT_RELEASED,RELEASED) — C0: extend only
                               (RELEASED C1 only when C1 is released for cloud)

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

`"debug_user": "CC0000000002"` makes breakpoints and the listener catch that
user's requests instead of yours, e.g. the technical user behind a
communication user (SOAP/OData). It persists: clear it afterwards, or
`run_class` is no longer caught. `debug_listen` prints the user it catches.
Asynchronous SOAP is processed later in bgRFC/AIF and was not caught this way.
Send that user's request from outside, in the background: `run_http(api=True)`
runs inline, so a caught request blocks the call and you cannot attach.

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
`full` exposes all 60, including the debugger. Descriptions are kept terse.

```bash
ADT_MCP_TOOLS=core python -m adt_mcp
```

## Security

- `systems.json`, `cookies/`, `*-cookies.txt` hold session secrets and are
  gitignored — never commit them.
- The server binds `127.0.0.1` only.
- **Stored passwords are plaintext.** A `username`/`password` is only kept to
  enable the automatic headless re-login when a session expires. For real systems
  prefer the cookie flows that store **no** password:
  - `mode: "browser"` — log in once in a visible browser; only session cookies
    are saved (the persistent profile keeps SSO so re-login is rare).
  - `mode: "cdp"` — attach to your already-authenticated Chrome.
  If you must keep a password, store it in an OS keyring / secrets manager and
  inject it into `systems.json` at deploy time rather than committing it.
