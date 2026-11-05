---
description: Check this machine, install what adt-mcp needs (asks first), then open the web admin to add SAP systems
allowed-tools: Bash, PowerShell, AskUserQuestion
---

Set up adt-mcp on this machine and open its web admin. Config lives in `~/.adt-mcp`.
Talk to the user in their language, short. Follow the steps in order.

In every command below, copy `"${CLAUDE_PLUGIN_ROOT}[refresh]"` exactly, quotes and
`[refresh]` included: `[refresh]` installs Playwright, which every login needs.
`UV` means `uv`, or the full path from step 1 when uv was just installed.

## 1. uv

Run `uv --version`. If it fails, ask the user (AskUserQuestion) whether to install uv,
the tool that downloads Python and the packages. On yes:

- Windows: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
- macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`

This shell's PATH does not see it yet, so use the full path:
`%USERPROFILE%\.local\bin\uv.exe` (Windows) or `~/.local/bin/uv`. Check it with `--version`.
On no: stop and say adt-mcp cannot run without uv.

## 2. Check

Run in the foreground (the first run downloads Python packages, allow 5 minutes):

```
UV run --no-project --with-editable "${CLAUDE_PLUGIN_ROOT}[refresh]" python -m adt_mcp.admin --check
```

- `OK: ready` → step 3.
- `MISSING browser` → ask the user whether to download a browser for SAP login
  (about 150 MB; only needed because neither Chrome nor Edge works). On yes run
  `UV run --no-project --with-editable "${CLAUDE_PLUGIN_ROOT}[refresh]" python -m playwright install chromium`,
  then run the check again. On no: continue to step 3 and tell the user that browser
  and user/password logins will fail until Chrome or Edge is installed.
- `MISSING playwright` → the command was changed; run it again exactly as written.
- Anything else (network, proxy): show the error and stop.

## 3. Open the admin

Run in the background (it keeps running; do not wait for it to exit):

```
UV run --no-project --with-editable "${CLAUDE_PLUGIN_ROOT}[refresh]" python -m adt_mcp.admin
```

It opens http://127.0.0.1:8766 in the browser by itself. If it prints
`ADMIN ALREADY RUNNING`, an admin was already up: it is reused. If that admin then
reports "Playwright not installed", it was started without `[refresh]`: ask the user to
stop it (end that background task or close the session that started it) and run step 3 again.

## 4. Tell the user

- Add each SAP system in the page and press "Đăng nhập & lưu" / Test.
- Then run `/mcp` and reconnect `plugin:adt-mcp:sap-adt` if it shows failed.
  Systems added later are picked up without a restart.
- If uv was installed in step 1: restart Claude Code once, so the SAP tools server finds uv.
- The admin can be stopped when done; the SAP tools keep working.
