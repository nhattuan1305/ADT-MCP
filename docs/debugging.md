# Debugging

Needs `allow_debug: true` on the system (see
[configuration.md](configuration.md#debugging)). Per-tool details are in the
`sap-adt-debug-*`, `sap-adt-run-class` and `sap-adt-run-http` skills.

## The flow

```
debug_set_breakpoint  → statement="…" lets the server find the executable line
debug_listen          → returns at once; the listener runs in the background
run_class / run_http  → run the code WHILE the listener waits
debug_poll            → state: listening → caught
debug_attach
debug_stack / debug_variables / debug_step
debug_detach          → releases the debuggee and returns the run's output
debug_clear_breakpoints
```

`debug_variables` needs explicit names, so read the source first. There is
no working "list what is in scope" call on this platform:
`getChildVariables` answers with `ME` alone whatever parent it is asked for.
`debug_set_variable` changes one of them at the stop; the run then goes on
with the new value.

Two things follow from how SAP works, not from choices made here:

- **Run the code while the listener is waiting.** A debuggee is only trapped
  by a listener that was already registered. `debug_listen` therefore returns
  immediately instead of blocking.
- **A breakpoint freezes the HTTP request that started the code.**
  `run_class` runs in the background for that reason, and the console output
  only arrives at `debug_detach` (or a later `debug_poll`).

## Debugging a Fiori app (RAP action, determination, validation)

Nothing here runs the code. You do, by clicking in the browser. An external
breakpoint is keyed on the ABAP *user*, so it traps any session of that user,
including the OData request the Fiori UI sends.

```
debug_set_breakpoint  DEV-100 CLAS ZBP_I_DEMO include="implementations" statement="READ ENTITIES"
debug_listen          DEV-100 seconds=600      ← wide enough to switch to the browser
      … now trigger the action in the Fiori app …
debug_poll            DEV-100                  → state: caught
debug_attach / debug_stack / debug_variables / debug_step
debug_detach          DEV-100                  → the OData request completes
```

Two things decide whether it works:

- **`include="implementations"`.** RAP handler code (`lhc_…` classes) is in
  the class's Local Types include. A behavior pool's `/source/main` is an
  empty shell, so a breakpoint there never fires. The returned id shows where
  it really landed (`…INCLUDE=…CCIMP.LINE_NR=131`).
- **Same ABAP user.** The Fiori session must run as the user in
  `/sap/bc/adt/core/http/systeminformation`. A different login is a different
  user and is never trapped.

While you sit at the breakpoint the OData request is held open, so the Fiori
UI spins and can hit its own gateway timeout. Detach promptly. A breakpoint
left armed with no listener is harmless: the code runs straight through.

## Without the browser: `run_http`

`run_http` sends the request yourself, in the background like `run_class`,
so a breakpoint reports `caught` the same way. Everything a behavior pool
does is reached through its OData service: actions directly, determinations
and validations through the create / PATCH / `Activate` that triggers them.

```
debug_set_breakpoint  DEV-100 CLAS ZBP_I_DEMO include="implementations" statement="…"
debug_listen          DEV-100
run_http              DEV-100 POST "/sap/opu/odata4/sap/zsb_demo/srvd/sap/zsd_demo/0001/Header(ID=…,IsActiveEntity=true)/SAP__self.Post"
                      body="{}" content_type="application/json" headers={"If-Match": "*"}
debug_poll / debug_attach / …
```

Job classes can run through a job-runner HTTP service, if your system has
one (an HTTP service that calls the class's `execute()` inside the request):
GET returns the parameter JSON, POST runs it. `get_job_catalog` shows the
parameters. `execute()` then runs in a dialog request, not in an application
job: code that reads its job context (`cl_apj_rt_api`, `sy-batch`) behaves
differently.

Anything but GET changes real data. Code started through `cl_abap_parallel`,
bgPF or events runs in its own session: it is a separate debuggee, and only
one is held at a time. Set the breakpoint in that code, `debug_listen`, send
the triggering request, then `debug_poll` until `caught`.

## Requests of a communication user (called from outside)

Requests to the `-api` host run as the communication user's `CC…` user, not
yours. Breakpoints in standard SAP code work too:

1. Set `debug_user` = that `CC…` user (web admin or `systems.json`). It
   persists: clear it afterwards, or `run_class` is no longer caught.
2. `debug_set_breakpoint(...)` on the code the API runs.
3. `debug_listen("DEV-100", seconds=300)`.
4. Send the request **from outside, in the background**. Not with
   `run_http(api=True)`: that runs inline, so a caught request blocks the
   call and you cannot attach.
   ```
   httpx.get(api_url + "/sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartner?$top=1",
             params={"sap-client": "100"}, auth=(api_username, api_password))
   ```
5. `debug_poll` → `caught … user CC0000000001` → `debug_attach` →
   `debug_stack` / `debug_variables(["sy-uname", …])` / `debug_step`.
6. `debug_detach` → the request finishes → `debug_clear_breakpoints`.

To find an API the communication user may call, use `run_http(…, api=True)`
with **no** breakpoint set. 403 `/IWBEP/CM_V4_COS/011` = the service is not
in the communication arrangement. Asynchronous SOAP is processed later in
bgRFC/AIF and was not caught this way.

## Cost on cloud

The ABAP session *is* the `SAP_SESSIONID` cookie, so the debugger's isolated
channels each need their own login. The first `debug_listen` and the first
`run_class` on a system take ~20–25 s while a headless login runs; afterwards
the sessions are reused. Channel cookies land in `cookies/<system>.debug.txt`
/ `.exec.txt` and are gitignored like the rest.

Breakpoints set here are **external** breakpoints keyed on the ABAP user, so
one left behind would open the debugger on a real session later. The server
deletes everything it set when it shuts down; `debug_clear_breakpoints` does
it on demand. The `ideId` is `adt-mcp`, distinct from Eclipse's, so your IDE
breakpoints are never touched.
