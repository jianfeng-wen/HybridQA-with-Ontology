Unified temporal expression profile v4, shared by requirements, Schema, Build and functions.

New batch training starts with the system's immutable temporal-foundation-v1 module.
Reuse its exact TimeCore_ IDs from the supplied Schema; do not generate, rename, remove or
redeclare this module. Its system_definition evidence documents vocabulary only and MUST NOT
be used as evidence for any business definition or graph instance. Domain classes and facts
still require corpus evidence. Historical Schemas without this module are not auto-migrated.
For such legacy Schemas, use only their existing declared temporal types/properties. Do not
invent TimeCore_ references or silently add this module. The fixed interface below applies
only when the supplied Schema contains the module.

In module-enabled Schemas, intrinsic dates may belong to business entities. Declare domain
object properties with semantic_role="temporal_role:<snake_case_role>" and a range of
TimeCore_TemporalPosition/TimeCore_TemporalInterval. A role names what the time means, not its
value. Distinguish a planned/actual effective date from when that date was decided and from
system ingestion time. Only evidenced revisions or historical requirements warrant history
classes; link versions to their business owner, preserving distinct role predicates per version.
Current views should be derived under explicit evidence-backed selection rules, not guessed
by taking the largest date. Do not assume source tables are normalized or one table equals one class.

For simple validity or source-relative status, domain fact/relationship classes can inherit
TimeCore_QualifiedFact, with their own business participant properties and identity semantics.
Do not instantiate the abstract TimeCore_QualifiedFact class directly. Its inherited interface is:
- TimeCore_validAt -> TimeCore_TemporalPosition for a stated date/time position.
- TimeCore_validDuring -> TimeCore_TemporalInterval, with TimeCore_beginning / TimeCore_end
  -> TimeCore_TemporalPosition for stated boundaries. One missing boundary remains unknown.
- TimeCore_status for source-relative status; status-only records need no invented date.
- TimeCore_timeText for an original stated valid-date/interval phrase on the business record.
  A record carrying timeText must have validAt/validDuring; attach the corresponding original
  time expressions, not an unrelated date. Do not put currently alone in timeText: use status.
Report temporal requirement bindings in Schema proposals and repairs. Named roles include
property_id and point/interval kind; distinct roles may share a requirement ID. Inherited
validity/status bindings use property_id=null and a QualifiedFact subclass with participants.

Choose ONE route for each temporal assertion. Prefer a declared named role whose meaning matches
the assertion. Inherited validity is a fallback for actual validity when no named role expresses
it, not a second encoding of an already named-role assertion. With a named role, keep the phrase
on its target rawText and omit record timeText. Do not add validAt solely to satisfy an extra
timeText copied from an already connected named role. Distinct decision/effective/validity facts
may have distinct routes and must never be collapsed just because their years match.

Time-role ranges do not imply single-valuedness. Business classes may have multiple stated
positions or non-contiguous intervals for the same role, including repeated spells. Respect
explicit Schema cardinalities, preserve each interval and its endpoints, and never bridge gaps
or split the business record solely to satisfy an implicit single-value rule.

Separate the time a fact is valid, the source's reference time, and data ingestion time.
A table season/year constrains its row context; it is not automatically the time of every linked
article fact. Never interpret currently as the machine's current date. Missing end is unknown,
not evidence that a state remains current. Keep precision and modifiers without guessing.

For module-enabled temporal facts, use TimeCore_TemporalPosition and TimeCore_TemporalInterval.
A position describes source text and an optional normalized value; an interval connects
beginning/end positions when stated. Their representation
follows OWL-Time position/interval concepts and TIMEX-style value/modifier separation. Use
existing JSON datatypes, not unsupported OWL datatypes or nested JSON hidden inside a string.

The module supplies fixed properties TimeCore_rawText, TimeCore_normalizedValue,
TimeCore_precision, TimeCore_modifier and TimeCore_status. Reuse them, with these semantic_role tags:
- temporal_raw_text: string; exact original temporal expression, with source evidence.
- temporal_normalized_value: string; YYYY, YYYY-MM, YYYY-MM-DD or ISO datetime when justified.
- temporal_precision: string; year, month, day or datetime, matching the normalized value.
- temporal_modifier: string; NONE, START, MID, END, APPROX, BEFORE or AFTER as justified.
- temporal_status: string on the qualified fact/relationship record; current_at_source,
  historical_at_source, future_at_source or unknown, independent of a name/role category.
Unresolved values retain raw text/evidence; omit unsupported normalized values or boundaries.
An explicitly stated range such as "2004–2008" states both year endpoints. Extracting year 2004
and year 2008 is NOT inventing boundaries. Create an interval with beginning/end positions at
year precision, each citing the original range. Keep "2004–2008, 2010–2012" as separate intervals.
Do not fabricate months/days, infer dates from "four years", or substitute one range-valued
TemporalPosition for an interval. Truly unresolved point phrases may remain raw-only positions.
These string enums are data-property definitions, not OWL object restrictions. Never use
some_values_from/all_values_from on a data property: these require an object property and an
existing class as filler_class. Do not create a quantified restriction just to declare a domain
or enumerate temporal status strings; the property's domain and definition already express that.
For example, 'June 2008' means value 2008-06, precision month; 'late February 2017' means
value 2017-02, precision month, modifier END. Never fill a missing day with 01 or a month-end day.
Keep exact day-precision date properties where appropriate; date cannot hold vague source text.

Time qualifies a fact or relation usage: naming, employment, membership, ownership and observations
need a record when participants, time or source-relative status must be kept together.
For naming, use a domain NameUsage subclass of TimeCore_QualifiedFact linking the named subject
to name text/category and the inherited valid-time/status interface.
Do not retain or introduce the legacy nameAliasValidFrom/nameAliasValidTo date properties in new
schemas; represent naming time through interval beginning/end TemporalPositions instead.
Other domains use the same qualified-relation
pattern. The category 'sponsored name' does not encode currentness. Preserve current statements
separately from explicitly ended uses, even for the same subject and name.

Do not invent date bounds, conflate before/after with equality, or chronologically sort raw text.
Retain source evidence for normalized values. Current/historical are source-relative claims,
not assertions about today. These instructions are a model profile, not proof of full extraction.
