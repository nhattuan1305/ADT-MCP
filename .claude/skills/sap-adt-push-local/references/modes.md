# push_local modes

Scope: exactly one of `phase` or `objects: ["TYPE:NAME", …]`. `status` also
accepts neither (= all objects); `accept_sap` needs `objects`.

## status (writes nothing to SAP)

Compares each local file with SAP's current source by hash; prints no source.

Per file:

| Value | Meaning |
| --- | --- |
| `same` | Local equals SAP. |
| `local_changed` | Only the local file changed since the last sync. |
| `sap_changed` | Only SAP changed since the baseline (e.g. an Eclipse edit). |
| `both_changed` | Both changed. |
| `differs` | Never synced, so unknown which side changed. |
| `missing` / `local_missing` | Object or local file does not exist. |
| `extra_on_sap` | A class include with code on SAP that is not in the manifest (an include holding only SAP's template comment does not count). |

Per object: active or not, package, last change time and user; if inactive,
whether the active version still differs. An object is `ok` only when every
entry is `same`; then the local files hold all its code and can be read
instead of SAP.

`status` records SAP's current hash as the **baseline** of each file that has
none yet. It never moves an existing baseline, so a later SAP edit stays
visible as `sap_changed`. Run it right after reading the reference sources,
before generating code.

## sync (writes inactive, never activates)

Creates missing objects, writes each file that differs from SAP as inactive,
then checks the object with the local sources. Per object it refuses, writing
nothing, when:

- an existing object has `action: create` but this case did not create it (no
  `created_by_this_manifest` mark for this system, package and case) → change
  the manifest to `edit`;
- a part's SAP source changed since its baseline (`sap_changed`) → merge into
  the local file, or `accept_sap` after the user agrees;
- a part of an existing object has no baseline yet → run `status` first.

An object with `activate_together` whose check finds errors is reported
`check: deferred` (errors listed, not blocking): a type that only exists after
activation (a DDLS for a class, a DRTY for a DDLS) is unknown to the check, so
SAP judges the group when activating it. Real errors can hide behind such an
error; activation shows them.

Every part is checked before any is written, so a class is never half
written. State is saved right after each part is written and read back.
`RESULT_JSON` lists `written_roles` per object.

## check (writes nothing)

Checks the local files of objects already on SAP. SAP does not check an
object that does not exist.

## activate

Activates the scope in one call. Refused, with nothing sent to SAP, unless the
last sync checked clean and neither the files nor SAP changed since.
`check: deferred` counts as clean for `activate_together` objects, but the
whole group (flagged objects of that phase) must be in the scope. Objects with
errors stay inactive with SAP's messages; the others of the group may become
active.

Activating a class also activates parts the manifest did not write, so it is
also refused when a class part not in the manifest has an inactive version
that differs from the active one (comment-only differences such as SAP's
template do not count). With `purpose: "ut"`, a listed part other than
`testclasses` may only differ in friend declarations (`CLASS ltc DEFINITION
DEFERRED [FOR TESTING]`, `... LOCAL FRIENDS ltc`, a `FRIENDS ltc` clause);
other changes are listed in the refusal.

## deploy

`sync`, then `activate`, then ABAP Unit of every CLAS in scope that has a
`testclasses` file, in one call and one reply (`== 1 sync ==`,
`== 2 activate ==`, `== 3 unit tests ==`, then `SUMMARY deploy`). Stops at the
first failing step:

- a check error in sync: nothing is activated, no tests run;
- an activation refusal or error: no tests run;
- a failing test: the code stays active (tests cannot undo it).

A clean class shows one summary line; a failing one lists its failed methods.
`RESULT_JSON` has `stopped` (`sync` / `activate` / `tests` / null) plus
`sync`, `activate` and `tests` per object. The refusals of `sync` and
`activate` apply unchanged. Prefer it to three separate calls.

## accept_sap (writes nothing to SAP)

Takes SAP's current source as the new baseline of the named objects, so the
next `sync` writes the local files over it. Use only after the user agreed to
overwrite the SAP change.

## Output

`output="both"` (default): table, `SUMMARY`, `RESULT_JSON`. `table`: without
`RESULT_JSON`. `json`: only the `RESULT_JSON` line. `max_errors` (1–100,
default 10) caps the messages shown per object.
