---
description: Open the adt-mcp web admin to add SAP systems and log in (config in ~/.adt-mcp)
allowed-tools: Bash, PowerShell
---

Start the adt-mcp web admin and open it in the browser.

1. If http://127.0.0.1:8766/ already answers, skip to step 3.
2. Run this in the background (it keeps running; do not wait for it to exit):

   ```
   ADT_MCP_HOME=~/.adt-mcp ADT_MCP_PORT=8766 uv run --no-project --with-editable "${CLAUDE_PLUGIN_ROOT}[refresh]" python -m adt_mcp
   ```

   In PowerShell set the variables with `$env:ADT_MCP_HOME="~/.adt-mcp"; $env:ADT_MCP_PORT="8766"` first.
   If `uv` is not found, stop and tell the user to install it:
   `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"` (Windows) or
   `curl -LsSf https://astral.sh/uv/install.sh | sh` (macOS/Linux), then reopen Claude Code.
   The first start downloads the Python packages and can take one to two minutes.
3. Wait until http://127.0.0.1:8766/ answers, then open it in the default browser.
4. Tell the user, briefly: add each SAP system there, press Test (cookie systems open a
   browser to log in), then run `/mcp` and reconnect `plugin:adt-mcp:sap-adt` if its
   tools failed earlier. Systems added later are picked up without a restart. Stop the
   admin with Ctrl+C or by ending that background task when done; the SAP tools keep working.
