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

Each virtual container may define two optional fields on the Virtual
Pages behavior:

* `virtual_id_pattern` — full-match regular expression; IDs that do not
  match raise `NotFound` without reading the known-ID file.
* `virtual_known_ids` — plain-text known-ID file (one virtual ID per
  line, readable only by editors with `cmf.ModifyPortalContent`). Each
  Zope process caches a compact sorted 64-bit hash index of the file
  and rebuilds it automatically when the stored file changes.

Before building a virtual page, `VirtualPagesTraverse` adapts the
container to `IEntityResolver` (`eea.virtualpages.interfaces`) and calls
`resolve(virtual_id)` → `Resolution.KNOWN`, `UNKNOWN` (raises
`NotFound`), or `UNDECIDED`.

When `resolve(virtual_id)` returns `UNDECIDED` and the container has
opted into the cold-start fallback — it has a `virtual_id_pattern`, no
`virtual_known_ids` file yet, and is configured as a Discodata connector
— traversal runs the container's own `connector-data` expander for the
virtual ID after building the virtual page. If a row is returned it is
attached as the virtual page's `connector_data` preload (served without
a second Discodata query); if no row is returned traversal raises
`NotFound`; upstream gateway failures propagate as 502/504 without being
cached. Containers without a `virtual_id_pattern` (such as the legacy
IED `facility` container) do not opt in and keep their previous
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
