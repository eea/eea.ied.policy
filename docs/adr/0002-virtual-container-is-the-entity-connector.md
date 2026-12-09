---
status: accepted
---

# A virtual container is its entity's own connector

A virtual container (e.g. BISE `/species`, IED `/facility`) is itself a Discodata connector whose stored SQL returns entity rows and declares the virtual ID parameter. The same SQL serves two purposes. Filtered by the virtual ID, it gives the entity row, from which derived values such as `code_2000`, `site_name` or `siteInspireID` are read. Unfiltered and reduced to the distinct virtual IDs, it gives the known-ID set. What exists is therefore whatever the container's SQL returns; a join across tables (e.g. `BISE.latest` and `EUNIS.latest`) is a content choice, not code. We chose this over a separate ID-source field pointing at another connector because one definition cannot drift from the other, and because the row is needed anyway for derived values.

## Consequences

- eea.api.dataconnector applies only declared filters (`queryparser.parseQuery`), so an undeclared virtual ID parameter would return the whole table: every ID would look like an existing entity and pages would show the wrong one. To make that impossible, eea.api.dataconnector treats the container's `virtual_id_parameter` as implicitly declared, both for the SQL filter and for the cache key, and as required on virtual requests. An explicit `table*param` declaration in `parameters` still wins, to qualify the column when the SQL joins tables.
- The SQL must return at most one row per virtual ID, so joins must not fan out.
- Derived values must be declared on the block connectors that receive them, as found by the #310348 inventory.
- For CSV-backed virtual containers, see [ADR-0003](0003-csv-containers-resolve-from-their-own-csv.md).
