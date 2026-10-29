# Evidence file format (data_preview_batch)

Each query with `out` writes one UTF-8 text file with LF line endings:

```
[data_preview] system DEV-100 | 2026-01-15 12:02
SELECT SalesDocument FROM I_SalesDocumentItem
SALESDOCUMENT
0000000004
0000000005
(2 of 209 rows)
```

- Line 1: tool, system, local date and time.
- Line 2: the SQL as given.
- Line 3: column names as SAP returns them (upper case), tab-separated.
- Then one line per row, tab-separated.
- Last line: `(1 row)`, `(N rows)`, or `(N of M rows)` when `max_rows` cut
  the result. A query with only aggregates and no GROUP BY (e.g.
  `COUNT(*)`) is always `(1 row)`.

Values:

- SAP's internal format: leading zeros kept, dates `20250422`.
- Tabs and line breaks inside a value become spaces; trailing blanks are
  dropped.
- Values over 200 characters are cut and end with `…`.

A failing query writes the header lines and `ERROR: <SAP message>` as
line 3.
