---
status: accepted
---

# CSV containers resolve from their own CSV

A CSV-backed virtual container (`dataprovider.files` with an uploaded `file`, where `eea.api.dataconnector` selects `provider_kind == "file"`) resolves virtual IDs directly from the `virtual_id_parameter` column of its own CSV file rather than from a separate `virtual_known_ids` file or scheduled refresh. The CSV column is indexed per process into the same compact `KnownIdIndex`, keyed on the CSV blob's ZODB oid/serial, column name and ID cap, so replacing the CSV takes effect on the next request without a restart.

As with Discodata cold-start containers, `virtual_id_pattern` is the explicit opt-in switch: containers without a pattern return `UNDECIDED` and keep legacy behaviour.

## Consequences

- `virtual_known_ids` on a CSV container is ignored, and `@virtual-ids-refresh` and `@virtual-ids-status` return `400 Bad Request` because no out-of-band refresh is needed.
- If a CSV is unreadable, missing its `virtual_id_parameter` column, or exceeds `VIRTUALPAGES_MAX_KNOWN_IDS` distinct IDs, the resolver caches the failure for that CSV revision, logs one warning with the reason, and falls back to `UNDECIDED` (IDs passing the pattern continue to serve `200`).
- Preload and `virtual_derived_parameters` follow the same plain-`GET` traversal path as Discodata containers.
