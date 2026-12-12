## Column ledger (mandatory)

Every table column must be accounted for. For each column of the CURRENT table,
including column 0 (which is often the row identity but may be a season or rank),
output exactly one `column_ledger` entry. A header that appears twice needs two
entries.

- `column`: the header text as written in the table.
- `disposition`: exactly one of
  - `identity` — this column carries the row entity's declared key or name;
  - `data_property` — this column is a literal value of the row entity;
  - `object_property` — this column names another entity, so it must be a relation;
  - `not_modeled` — this column is deliberately not abstracted.
- `element_ids`: the Schema ids you added or reused for this column.
  - `identity` / `data_property`: cite the **data property** id (for `identity`, the
    id must be part of a class `primary_key` path).
  - `object_property`: cite the **object property** id — the edge itself, never the
    target class id. Create the property if it does not exist yet.
  - `not_modeled`: leave empty.
  Every id must exist in the patched Schema. Never cite an id you did not add or
  cannot reuse.
- `reason`: required for `not_modeled` (for example a merged header, a footnote, a
  decorative column, or no business meaning). One short sentence.

Rules:

- Do not skip a column. A column that is neither modeled nor explicitly rejected is an
  error, even when the column looks uninteresting.
- Do not give one column two dispositions. If a column could be either a literal or a
  relation, decide which one the table actually stores and say why in `reason`.
- `object_property` is required when the column values are entities that the Schema
  models as classes (a club, a stadium, a city, a competition, a season). Storing such
  a column as a literal string loses every join that the question needs.
- `identity` is required when the column is the row's own name or declared key, and the
  corresponding property must appear in a class `primary_key` path.
- Keep the ledger consistent with the patch: every cited id must be part of the patched
  Schema, and every new class/property you add only for a column must be cited by that
  column's entry.
