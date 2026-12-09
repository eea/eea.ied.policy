# REST services on virtual pages

All registered for the `IVirtualPage` marker, which extends
`IDexterityContent` so they win over plone.restapi's defaults via
adapter specificity.

## `GET /<container>/<id>`

`VirtualPageGet` (subclass of `plone.restapi.services.content.get.ContentGet`).

Behaviour:
1. Compute deterministic ETag from
   `template._p_serial + virtual_id + sorted(overrides)`.
2. If `If-None-Match` matches → `304 Not Modified`.
3. Set `ETag` response header.
4. Defer to standard `ContentGet.reply()` → standard payload, plus
   `is_virtual: true` and `virtual_id` injected by the custom
   serializer.

(A virtual page marked with `_v_not_found = True` in a subscriber is
rejected with `NotFound` during traversal before reaching the service.)

## `POST /<container>/<id>`

`VirtualPagePost` → `405 Method Not Allowed` with `Allow: GET, PATCH`.
Body explains: edit the template directly.

## `DELETE /<container>/<id>`

`VirtualPageDelete` → `405 Method Not Allowed` (same shape).

## `PATCH /<container>/<id>`

`VirtualPagePatch`:
* Reads `_v_virtual_overrides` from the proxy.
* Drops those fields from the JSON body (`request["BODY"]` rewritten).
* Forwards the request to the real template (`self.context = template`).
* Standard `ContentPatch.reply()` then applies the remaining fields
  persistently.

Example:
```bash
curl -X PATCH .../<container>/<id> \
  -d '{"title":"hacked","description":"writes","blocks":{"new":"data"}}'
# title: stripped (in overrides)
# description, blocks: applied to /<container>
```

## `GET /<container>/<id>/@types/<portal_type>`

`VirtualPageTypesGet`:
* Calls standard `TypesGet.reply()` to get the schema.
* Removes any field whose name is in `_v_virtual_overrides` from
  `properties`, `fieldsets[*].fields`, and `required`.
* Volto's edit form auto-skips them.

## `POST /<container>/<id>/@workflow` and `PATCH /@workflow`

`VirtualPageWorkflowBlock` → `405 Method Not Allowed` with
`Allow: GET`. GET `@workflow` keeps using the standard service and
returns the template's workflow state.

## Locking

`VirtualPageLockable` adapter forwards every `wl_*` operation to the
real template via `aq_parent(aq_inner(virtual))`. Lock attempts that
Plone's edit form fires (`lockOnEditBegins`) succeed without
corrupting the proxy. The template ends up locked, which is the
correct semantic.

## REST services on virtual containers

Registered for `IVirtualPagesContainer` under the permission
`eea.virtualpages: Refresh known IDs` (granted by default to `Manager`,
`Site Administrator`, and `Editor`). Calling either endpoint on a
virtual page returns `405 Method Not Allowed`.

### `POST /<container>/@virtual-ids-refresh`

`VirtualIdsRefreshPost` (registered only when `eea.api.dataconnector`
is installed). Runs the container's own connector SQL reduced to
distinct values of `virtual_id_parameter`, replaces `virtual_known_ids`
only on a non-empty, within-cap result, records the outcome in a
container annotation, and logs one summary line. On any failure the
previous known-ID file and last success record are kept.

Status codes and responses:
* `200 OK` — `{"status": "ok", "id_count": <int>}`
* `400 Bad Request` — `{"status": "error", "reason": "..."}` (missing
  `virtual_id_parameter`, `sql_query`, `endpoint_url`, or unparseable SQL),
  or `{"error": {"type": "BadRequest", "message": "..."}}` on a CSV
  container (which resolves directly from its CSV file)
* `401 Unauthorized` / `403 Forbidden` — anonymous or lacking permission
* `405 Method Not Allowed` — called on a virtual page instead of the container
* `422 Unprocessable Entity` — distinct values exceeded `VIRTUALPAGES_MAX_KNOWN_IDS`
* `502 Bad Gateway` — transport error, non-2xx, malformed payload,
  Discodata `{"errors": ...}`, or empty result
* `504 Gateway Timeout` — Discodata connect or read timeout
* `500 Internal Server Error` — unexpected error (still recorded and logged)

### `GET /<container>/@virtual-ids-status`

`VirtualIdsStatusGet` (registered unconditionally; read-only, commits no
database writes). Returns resolver health for the container:

```json
{
  "configured": true,
  "id_pattern": "\\d+",
  "known_id_file_size": 15,
  "id_count": 3,
  "last_success_at": "2026-12-07T14:00:00+00:00",
  "last_success_count": 3,
  "last_failure_at": null,
  "last_failure_reason": null
}
```

Status codes: `200 OK`, `400 Bad Request` (on a CSV container, which
resolves directly from its CSV file), `401 Unauthorized` /
`403 Forbidden`, `405 Method Not Allowed` (on a virtual page).

## Things still routed to standard plone.restapi

Anything not listed above (`@navigation`, `@breadcrumbs`, `@inherit`,
`@history`, etc.) goes through the default services. They generally
work because the proxy looks like a legitimate `Document` to them.
