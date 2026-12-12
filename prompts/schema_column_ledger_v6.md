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
  - `identity` / `data_property`: cite the **data property** id. Use `identity` only when
    that id is already part of a declared class `primary_key`; you cannot add a key to an
    existing class, so declare `data_property` when it is not a key yet.
  - `object_property`: cite the **object property** id — the edge itself, never the
    target class id. Create the property if it does not exist yet.
  - `not_modeled`: leave empty.
  Every id must exist in the patched Schema. Never cite an id you did not add or
  cannot reuse. To reuse an existing element, cite it here and do **not** repeat it in a
  *_upsert list.
- `reason`: required for `not_modeled` (for example a merged header, a footnote, a
  decorative column, or no business meaning). One short sentence.
- `cardinality`: `single` or `multi`. Declare `multi` when the cells of that column
  usually hold several values — a list, a range, or several years/names separated by
  comma, semicolon, slash, dash or "and". A thousands separator (`54,208`) is one
  number, not a list.
- `role`: when the same header appears more than once, or two headers describe the
  same kind of thing, give every occurrence a distinct short role label and model them
  with different properties. Leave empty for a unique column.
- `addressable`: required when `cardinality` is `multi`; state how each value stays
  individually queryable (for example "one fact per year", or "an association record
  keyed by club and year"). A question may filter on a single member, so a joined
  string is not addressable.

Also check the question's constants: every year, ordinal (`58th`), number, month or
quoted phrase in the question should be reachable from a column you dispositioned. If a
constant only appears inside a multi-value cell, that column must be `multi` with an
`addressable` description, otherwise the filter cannot be expressed.

## Question constant ledger (mandatory)

Output one `constant_ledger` entry for every year, ordinal, number, month or quoted
phrase that appears in the question:

- `constant`: the constant as written.
- `source`: where it lives and how it is carried
  - `table_column` — it occurs in a table cell and the column that holds it is in your
    `column_ledger`;
  - `linked_text` — it does not occur in the table but does occur in the linked text;
    add the class/property that will carry the passage fact (an edition, event or
    association record is typical) and cite it in `element_ids`;
  - `unavailable` — it occurs neither in the table nor in the linked text. Explain why
    in `reason`; the run will then abstain instead of guessing.
- `element_ids`: the Schema ids that carry the constant (required unless `unavailable`).
- `reason`: required for `unavailable`.

Never claim `linked_text` for something that only appears in the table, and never claim
`table_column` for something that only appears in the linked text.

Rules:

- Do not skip a column. A column that is neither modeled nor explicitly rejected is an
  error, even when the column looks uninteresting.
- Do not give one column two dispositions. If a column could be either a literal or a
  relation, decide which one the table actually stores and say why in `reason`.
- `object_property` is required when the column values are entities that the Schema
  models as classes (a club, a stadium, a city, a competition, a season). Storing such
  a column as a literal string loses every join that the question needs.
- `identity` is for a column that is the row's own name or key and whose property is
  already in a class `primary_key` path. When the row's name is not a declared key yet,
  declare it `data_property` and say so in `reason`.
- Keep the ledger consistent with the patch: every cited id must be part of the patched
  Schema, and every new class/property you add only for a column must be cited by that
  column's entry.
