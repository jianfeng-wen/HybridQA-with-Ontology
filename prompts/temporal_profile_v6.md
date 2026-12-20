Unified temporal expression profile v1, shared by requirements, Schema, Build and functions.

Separate the time a fact is valid, the source's reference time, and data ingestion time.
A table season/year constrains its row context; it is not automatically the time of every linked
article fact. Never interpret currently as the machine's current date. Missing end is unknown,
not evidence that a state remains current. Keep precision and modifiers without guessing.

For temporal facts, use reusable Schema concepts TemporalPosition and TemporalInterval.
TemporalPosition describes a time position with source text and an optional normalized value;
TemporalInterval connects beginning/end TemporalPositions when stated. Their representation
follows OWL-Time position/interval concepts and TIMEX-style value/modifier separation. Use
existing JSON datatypes, not unsupported OWL datatypes or nested JSON hidden inside a string.

Use these exact semantic_role tags for corresponding data properties (property IDs are declared
by S, with domain/range compatible with the chosen record classes):
- temporal_raw_text: string; exact original temporal expression, with source evidence.
- temporal_normalized_value: string; YYYY, YYYY-MM, YYYY-MM-DD or ISO datetime when justified.
- temporal_precision: string; year, month, day or datetime, matching the normalized value.
- temporal_modifier: string; NONE, START, MID, END, APPROX, BEFORE or AFTER as justified.
- temporal_status: string on the qualified fact/relationship record; current_at_source,
  historical_at_source, future_at_source or unknown, independent of a name/role category.
Unresolved values retain raw text/evidence; omit unsupported normalized values or boundaries.
These string enums are data-property definitions, not OWL object restrictions. Never use
some_values_from/all_values_from on a data property: these require an object property and an
existing class as filler_class. Do not create a quantified restriction just to declare a domain
or enumerate temporal status strings; the property's domain and definition already express that.
For example, 'June 2008' means value 2008-06, precision month; 'late February 2017' means
value 2017-02, precision month, modifier END. Never fill a missing day with 01 or a month-end day.
Keep exact day-precision date properties where appropriate; date cannot hold vague source text.

Time qualifies a fact or relation usage: naming, employment, membership, ownership and observations
need a record when participants, time or source-relative status must be kept together.
For naming, use NameUsage linking the named subject to name text/category and TemporalInterval/status.
Do not retain or introduce the legacy nameAliasValidFrom/nameAliasValidTo date properties in new
schemas; represent naming time through interval beginning/end TemporalPositions instead.
Other domains use the same qualified-relation
pattern. The category 'sponsored name' does not encode currentness. Preserve current statements
separately from explicitly ended uses, even for the same subject and name.

Do not invent date bounds, conflate before/after with equality, or chronologically sort raw text.
Retain source evidence for normalized values. Current/historical are source-relative claims,
not assertions about today. These instructions are a model profile, not proof of full extraction.
