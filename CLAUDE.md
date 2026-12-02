# ADT MCP: hướng dẫn cho agent làm việc trong repo này

MCP server (Python, FastMCP) đọc/ghi ABAP qua SAP ADT, kèm web admin.

## Bố cục

- `src/adt_mcp/server.py`: đăng ký tool (`@tool("…")`), `CORE_TOOLS`,
  `HIDDEN_TOOLS`. Docstring của tool là mô tả model thấy.
- `src/adt_mcp/adt_client.py`: gọi ADT. Các module khác: debugger,
  `push_local`, `preview_batch`, `registry` (cấu hình system).
- `.claude/skills/sap-adt-<tool>/SKILL.md`: một skill cho mỗi tool đang bật.
  Mẫu: `.claude/skills/TEMPLATE.md`.
- `docs/`: tài liệu cho người đọc. `docs/tools.md` là mục lục tool.
- `templates/CLAUDE.sap-adt.md`: file mẫu cho project dùng MCP này.
- `.claude-plugin/plugin.json` (Claude Code) và `.github/plugin/plugin.json`
  (Copilot CLI): hai manifest plugin, sửa cái này thì sửa cái kia;
  `tests/test_plugin_manifest.py` bắt lệch.
- `tests/`: pytest, không cần SAP.

## Chạy và test

- Chạy test: `python -m pytest` (dùng `.venv\Scripts\python` nếu có).
- Không chạy `uv run` / `uv sync` khi server đang chạy: nó cài lại `.venv`
  và làm hỏng tiến trình đang dùng.
- Sửa `src/` xong phải restart server thì tool mới chạy code mới.

## Bắt buộc khi thêm, sửa, xoá hoặc ẩn một MCP tool

Làm hết trong cùng một thay đổi:

1. **Skill**: tạo hoặc sửa `.claude/skills/sap-adt-<tool>/SKILL.md` theo
   `.claude/skills/TEMPLATE.md`. Tên thư mục = `sap-adt-` + tên tool đổi `_`
   thành `-`. Chữ ký, giá trị mặc định, quyền cần có (`allow_write`,
   `allow_delete`, `allow_debug`) phải khớp code. Xoá hoặc đưa tool vào
   `HIDDEN_TOOLS` thì xoá thư mục skill.
2. **Mục lục**: thêm/sửa dòng trong bảng ở `docs/tools.md` (nhóm, dấu
   `core`/`write`/`delete`/`debug`), cập nhật số tool và số tool core nếu
   đổi.
3. **Template agent**: cập nhật danh mục tool, bảng "Chọn tool theo câu hỏi"
   và quy tắc an toàn trong `templates/CLAUDE.sap-adt.md` nếu tool ghi, chạy
   code hoặc đổi hành vi.
4. **Tài liệu khác**: đổi cấu hình (field `systems.json`, biến môi trường)
   thì sửa `docs/configuration.md`; đổi luồng debug thì sửa
   `docs/debugging.md`.
5. **Kiểm tra**: chạy `python -m pytest tests/test_skills.py`. Test này báo
   tool không có skill, skill thừa, frontmatter sai, hoặc tài liệu lộ số TR,
   host tenant, user id thật.

Sửa hành vi của tool mà không sửa skill là chưa xong việc: agent dùng MCP
đọc skill, không đọc code.

## Quy tắc ghi ở đâu

- File này là quy tắc chung của project: commit theo repo, mọi người và mọi
  agent đều đọc. Quy tắc làm việc cho project này ghi vào đây.
- Không ghi quy tắc project vào memory local của agent (auto-memory). Memory
  chỉ nằm trên một máy, người khác và agent khác không thấy.
- Thông tin môi trường thật (system, user, mật khẩu, cookie) chỉ nằm trong
  `systems.json` / `cookies/` (đã gitignore), không ghi vào file này.

## Quy tắc nội dung tài liệu và skill

Áp dụng cho `docs/`, `.claude/skills/`, `README.md`, `templates/`, file này,
docstring của tool và commit message.

- Không ghi thông tin môi trường hay dữ liệu nhạy cảm:
  - tên system, client, host/URL tenant, IP;
  - số transport request (TR), package, tên object của dự án/khách hàng;
  - user id (`CB…`, `CC…`), họ tên, email người thật;
  - mật khẩu, cookie, token, communication user/password;
  - dữ liệu nghiệp vụ thật lấy từ `data_preview`, dump, log.
- Dùng placeholder trong `.claude/skills/TEMPLATE.md`: `DEV-100`, `ZDEMO`,
  `DEVK900123`, `CB0000000001`, `CC0000000001`, `my000000.s4hana.cloud.sap`.
- Output thật dán vào ví dụ phải đổi hết tên sang placeholder trước.
- Số đo ghi "đo trên một tenant test", không ghi tên tenant.
- `tests/test_skills.py` tự quét số TR, host tenant, user id có dạng thật.
  Test không bắt được tên system hay tên object, nên vẫn phải tự rà.
- Skill viết tiếng Anh, ngắn, nói khi nào dùng và vì sao. Chi tiết dài để
  trong `references/` cạnh `SKILL.md`.
- Chi tiết của một tool chỉ nằm trong skill của nó. `docs/` chỉ trỏ tới,
  không chép lại.
