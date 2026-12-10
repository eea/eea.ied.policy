# Architecture

## What this addon does

Turns any Plone Dexterity page into a "template" that responds at
infinite virtual sub-URLs. `/folder` stays a normal page; `/folder/<id>`
returns a transient proxy of `/folder` with the `id` segment as its id
and any per-request mutations subscribers apply.

## Lifecycle of a request

```
URL: /<container>/<id>[/sub-path]

  ZPublisher
       │
       ▼
  /<container>  ── real Plone object, has IVirtualPagesContainer marker
       │
       ▼  publishTraverse(<id>)
  VirtualPagesTraverse  (eea.virtualpages.traversal)
       │
       ├── reserved name?  ──► standard publishing (DexterityPublishTraverse)
       ├── real child?     ──► return that child
       ├── IEntityResolver ──► UNKNOWN raises NotFound (0 Discodata calls)
       │
       ▼  _build_virtual(template, id, request)
  copy(aq_base(template))
   ├── virtual.id = <id>
   ├── virtual.title = "<template.title> - <id>"   (default; subscribers may override)
   ├── alsoProvides(virtual, IVirtualPage)
   ├── virtual._p_jar = TransientJar()             (no-op ZODB connection)
   └── virtual.__of__(template)                    (acquisition wrapper)
       │
       ▼ notify(VirtualPageBuiltEvent)
  Subscribers (eea.virtualpages.subscribers + your own)
   ├── inject_virtual_id_param   → updates `data_query`
   ├── enrich_<your-container>   → set title, description, custom attrs
   ├── event.set_field(name, v)  → mutate + register override
   └── event.virtual._v_not_found = True         → raises NotFound in traversal
       │
       ▼
  virtual._v_virtual_overrides = frozenset(...)   (id, title, virtual_pages_*, … + subscriber overrides)
       │
       ▼
  REST service dispatch:
   ├── GET     → VirtualPageGet (ETag + standard payload)
   ├── PATCH   → VirtualPagePatch (strip overrides, write to template)
   ├── POST    → 405
   ├── DELETE  → 405
   ├── @types  → VirtualPageTypesGet (filter overrides from schema)
   └── @workflow POST/PATCH → 405
       │
       ▼
  Serializer:
   └── VirtualPageSerializer adds is_virtual + virtual_id keys
       │
       ▼
  HTTP response
```

## Entity resolver

Each virtual container may define three optional fields on the Virtual
Pages behavior:

* `virtual_id_pattern` — full-match regular expression; enables the
  existence check for Discodata and CSV containers. IDs that do not
  match raise `NotFound` without reading the known-ID or CSV file.
* `virtual_known_ids` — plain-text known-ID file (one virtual ID per
  line, readable only by editors with `cmf.ModifyPortalContent`). Used
  by Discodata containers (ignored by CSV containers, which resolve from
  their uploaded `file` directly). Each Zope process caches a compact
  sorted 64-bit hash index of the file and rebuilds it automatically when
  the stored file changes.
* `virtual_derived_parameters` — optional list of entity-row column names
  (e.g. `code_2000`, `site_name`) copied from the preloaded entity row
  into the virtual page's `data_query` filters (replacing existing
  entries of the same name). The container's SQL or CSV must return at
  most one row per virtual ID. If the container's SQL joins multiple
  tables, declare `table*<virtual_id_parameter>` in `parameters` so the
  virtual-ID filter is table-qualified.

Before building a virtual page, `VirtualPagesTraverse` adapts the
container to `IEntityResolver` (`eea.virtualpages.interfaces`) and calls
`resolve(virtual_id)` → `Resolution.KNOWN`, `UNKNOWN` (raises
`NotFound`), or `UNDECIDED`.

* **CSV-backed containers** (the container has `dataprovider.files` and
  an uploaded CSV in `file`): when `virtual_id_pattern` is set, the
  resolver indexes the `virtual_id_parameter` column of the CSV into the
  same cached `KnownIdIndex` keyed on the CSV file's oid/serial and
  column name, ignoring `virtual_known_ids`. Replacing the CSV file rebuilds the index
  automatically on the next request. If the CSV is unreadable, missing
  that column, or exceeds `VIRTUALPAGES_MAX_KNOWN_IDS` distinct IDs, the
  resolver caches the fallback for that revision, logs one warning with
  the reason, and answers `UNDECIDED` (IDs passing the pattern keep
  legacy behaviour). Without `virtual_id_pattern`, CSV containers return
  `UNDECIDED` and keep legacy behaviour.
* **`KNOWN` on a Discodata connector or CSV container:** on plain `GET`
  page requests (no `@…` sub-path on the traversal stack, including
  `?expand=connector-data`), traversal loads the entity row once via
  `connector-data`, stores it on `virtual.connector_data` so the
  expander serves it without a second provider read, and copies any
  `virtual_derived_parameters` into `virtual.data_query` (and the
  preload's echoed `data_query`). A missing row raises `NotFound` and
  logs a warning that the known-ID set is stale; upstream failures on
  Discodata (timeouts, HTTP 5xx, Discodata `errors` answers) propagate as
  `502`/`504` uncached. On `@…` sub-path
  requests (such as `…/<id>/@connector-data`), preload is skipped so the
  endpoint runs its own filtered/paged query.
* **`UNDECIDED` with cold-start opt-in:** when the container has a
  `virtual_id_pattern`, no `virtual_known_ids` file yet, and is a
  Discodata connector, traversal runs the container's `connector-data`
  expander on every request shape to check existence (no row raises
  `NotFound`; upstream failures propagate as `502`/`504` uncached), and
  stores the preload and derived parameters only on plain `GET` page
  requests. Containers without a `virtual_id_pattern` (such as the
  legacy IED `facility` container) do not opt in and keep their previous
  behaviour.

To replace the default resolver for a
specific container, register a more specific adapter:

```python
from zope.component import adapter
from zope.interface import implementer
from eea.virtualpages.interfaces import (
    IEntityResolver,
    IVirtualPagesContainer,
    Resolution,
)

class IMyContainer(IVirtualPagesContainer):
    pass

@implementer(IEntityResolver)
@adapter(IMyContainer)
class MyResolver:
    def __init__(self, context):
        self.context = context

    def resolve(self, virtual_id):
        return Resolution.KNOWN if exists(virtual_id) else Resolution.UNKNOWN
```

## Stored filters

For virtual containers and virtual pages (contexts with a
`virtual_id_parameter`), stored `data_query` filters combine with
`@connector-data` requests as follows (example container `books` with
stored `book_id = BK0001` as ID default and `language = English` as a
preset):

| Request | container endpoint `…/books/@connector-data` | virtual page endpoint `…/books/BK0001/@connector-data` |
|---|---|---|
| no filters | all English books | BK0001, English |
| `genre = Romance` | English Romance books | BK0001 if English and Romance |
| `book_id = BK0007` | BK0007, if English | BK0001 (pinned) |

* **Endpoints (`@connector-data`):** on the container endpoint, the
  virtual-ID default row is dropped while other stored preset filters are
  kept. Request filters merge in by index, replacing matching stored
  presets except the pinned virtual ID on a virtual page.
* **Pages (`GET /<container>`, `GET /<container>/<id>`):** all stored
  filters apply (including the ID default). Container pages auto-expand
  `connector-data` only when the container itself is the published
  object (never inside parent `?fullobjects=1` or `@search` listings),
  while known virtual pages serve their traversal preload.
* **Guard:** a Discodata container whose stored `data_query` has no
  non-empty row for its `virtual_id_parameter` is not auto-expanded on
  the container page, avoiding an unfiltered upstream query per page
  view. Errors during automatic expansion are logged and fall back to
  the unexpanded component.
* **Known-ID set & stored filters:** both CSV index builds and Discodata
  `@virtual-ids-refresh` apply the container's stored `data_query`
  presets (every row other than the virtual-ID default) when deciding
  which IDs exist. On Discodata containers, stored non-ID filters must
  be declared in `parameters` (table-qualified if needed, e.g.
  `t1*language`) for `@virtual-ids-refresh` to apply them; undeclared
  filters are skipped with a warning. After changing a Discodata
  container's stored filters, run `@virtual-ids-refresh` so
  `virtual_known_ids` reflects the new filter set.
* **Non-virtual pages:** keep the standard `eea.api.dataconnector` rule
  (request filters replace stored filters; `connector-data` is not
  auto-expanded).

## Configuration

Environment variables controlling resolver refresh, logging, and paging:

* `VIRTUALPAGES_MAX_KNOWN_IDS` (default `2000000`) — maximum number of
  distinct IDs accepted during `@virtual-ids-refresh`; refreshes above
  the cap fail with `422` and keep the previous file.
* `VIRTUALPAGES_RESOLVER_LOG_INTERVAL` (default `300.0`, seconds) —
  per-process interval for logging resolver outcome counters (`known`,
  `unknown`, `malformed`, `undecided`). Read once at import; `0` logs on
  every resolution.
* `DISCODATA_DISTINCT_PAGE_SIZE` (default `10000`, read by
  `eea.api.dataconnector`) — `nrOfHits` requested per page when fetching
  distinct IDs from Discodata.

**Memory:** each Zope process keeps a sorted 64-bit hash array of about
8 bytes per ID (about 16 MB at the 2,000,000 cap). Building or replacing
the index requires transient memory proportional to the ID count while
sorting and deduplicating.

## Why a transient shallow copy

* Editor wants ONE place to edit blocks → single template.
* Each request gets a unique `id` → cannot reuse the persistent
  template object directly (the URL/serialized id would always be the
  template's).
* Acquisition + a non-persistent shallow copy gives a fully
  Plone-aware object with the right URL, navigation context, and view
  dispatch — without polluting ZODB.

## Why the fake jar

Persistent objects call `_p_jar.register(self)` on every non-`_v_*`,
non-`_p_*` attribute write. With `_p_jar = None` that crash on the
first subscriber that sets `virtual.title = ...`. `TransientJar`
silently swallows every Connection method. `_v_not_found` and
`_v_virtual_overrides` use the volatile `_v_` prefix so they bypass
persistence entirely (faster + correct).

## Why we patch plone.rest

`RESTWrapper.publishTraverse` instantiates `DefaultPublishTraverse`
directly, bypassing every registered `IPublishTraverse` adapter. Under
`/++api++/<container>/<id>` our adapter would never fire. The patch in
`patches.py` consults the IPublishTraverse adapter when the wrapped
context provides `IVirtualPagesContainer` — minimal scope, no other
codepaths affected.
