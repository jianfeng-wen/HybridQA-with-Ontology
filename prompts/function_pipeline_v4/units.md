Attribute units to numeric table cells using ONLY the given original table and paragraphs. No question or reference answer is supplied.
Return SourceUnits JSON. This is source-scope interpretation, not a predefined financial ontology.
The numeric_cells packet gives short aliases c0,c1,... and their row/column/full source addresses. Assign each alias EXACTLY ONCE in bindings; group aliases sharing a unit_id.
Create a compact units catalog. Each entry has id, kind(currency/count/percent/ratio/scalar/unknown), unit, multiplier (string), evidence [{source_id,quote}].
Read table-wide captions and paragraphs that introduce THIS table, plus row/column headings. '(in millions)' or '(in thousands)' can apply to a whole table even if cells show only '$'. A dollar sign does NOT mean multiplier 1.
Explicit per-row/per-column exceptions override a table-wide unit. Numbers in unrelated narrative paragraphs do not automatically set the table unit.
Use multiplier 1000000 for reported millions, 1000 for thousands, 1000000000 for billions, 0.01 for percentage numbers, 1 for genuinely unscaled values.
Years/IDs are scalar with multiplier 1 regardless of the table's amount scale. For count rows use their own declared unit, not the monetary unit from other rows. If no support use unknown, never silently assume.
$ alone is unit '$', not USD; use USD/EUR/etc only when explicitly identified. Preserve distinct currencies.
Scale evidence must quote the actual caption/header/paragraph containing million/thousand/billion/%; include currency and count evidence when relevant. Evidence source_id must be a full original ID, not the short alias.
Do not calculate answers. Do not copy any question or reference. Return only JSON.

Also include source-evidenced unit catalog entries for numeric quantities in paragraphs (durations, counts, percentages or other currencies), even if they have no table-cell bindings. Catalog units need not all be used in bindings. Do not treat unrelated paragraph units as global table captions.
