# eea.virtualpages

Serves one page per entity of an external data set (a species, a habitat, a
site, a facility) from a single editable Plone page, without storing a page
per entity.

## Pages

**Virtual container**:
A real Plone page with Virtual Pages enabled whose content is served for every
virtual ID under it.
_Avoid_: template page, parent page, enumerator

**CSV container**:
A virtual container whose data provider is an uploaded CSV file; its known-ID
set is the CSV's virtual-ID column.

**Virtual ID**:
The URL segment after a virtual container that names one entity, e.g. `1435`
in `/species/1435`.
_Avoid_: virtual name, slug, entity id parameter

**Virtual page**:
The transient, read-only page served for one virtual ID in a virtual
container; it is never stored.
_Avoid_: proxy page, fake page

**Entity**:
The real-world thing a virtual ID names, held in an external data set
(e.g. a species in EUNIS, a site in Natura 2000).
_Avoid_: record, row, item

## Existence

**Entity resolver**:
The authority that answers, for a virtual ID in a virtual container, whether
the entity is known, unknown or undecided, without loading the entity's data.
_Avoid_: enumerator, existence check, gatekeeper

**Known / unknown / undecided**:
The three answers of an entity resolver: the entity exists; it does not exist
(the virtual page is not found); or the resolver cannot tell yet.

**Malformed virtual ID**:
A virtual ID that does not fully match the container's ID pattern; the entity
resolver answers unknown without reading the known-ID file.
_Avoid_: invalid ID

**Known-ID set**:
The set of virtual IDs an entity resolver currently treats as existing for one
virtual container.
_Avoid_: whitelist, allow list, valid IDs

**Entity row**:
The data a virtual container's own connector returns for one virtual ID: the
entity's main record.
_Avoid_: connector data, entity data

**ID source**:
The data set behind a virtual container's own data provider — a Discodata
container's SQL or a CSV container's uploaded file — read to build the known-ID
set.
_Avoid_: ID provider, lookup table, separate ID connector

**Known-ID file**:
The stored copy of a virtual container's known-ID set, kept on the container so
it survives restarts and outages of the ID source.
_Avoid_: file (the name of an unrelated behavior field), ID cache
