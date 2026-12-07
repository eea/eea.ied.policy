---
status: accepted
---

# The known-ID set is a stored file, refreshed out of band

Incident #309949 showed that bots flooding entity pages with random IDs turn every request into a Discodata query. To answer 404 for unknown virtual IDs with zero Discodata queries, each virtual container keeps a known-ID file (field `virtual_known_ids`). A refresh writes that file: an editor action or a scheduled job runs the container's ID query once, keeping the previous file if the query fails, returns an error answer, returns nothing, or exceeds the size cap. Each Zope process answers lookups from a compact in-memory index of the file, never from Discodata. Visitor requests never trigger a refresh and never write to the database.

## Considered Options

- **In-memory set per process, refreshed by a background thread** (the wording of Redmine #310349). Rejected: a process that starts while Discodata is down has no set; every process loads its own copy from Discodata; and background threads in Zope need careful site and database-connection handling.
- **Per-ID existence query with cached answers.** Rejected: bot IDs never repeat, so the cache never hits and every request still reaches Discodata. The timeouts and circuit breakers in eea.api.dataconnector (#310184) protect Plone threads, not Discodata's query volume.

## Consequences

- An entity added to the ID source after the last refresh is not found until the next refresh (daily by default, or the editor action).
- Until a container's first successful refresh, the entity resolver answers undecided. The cold-start fallback (running the container's own row query, one Discodata query per new ID) runs only for Discodata-connector containers that have an ID pattern and no known-ID file yet; other undecided containers (such as the legacy IED facility container) keep today's behaviour. That fallback is only safe with the #310184 timeouts, so it ships together with that eea.api.dataconnector release.
