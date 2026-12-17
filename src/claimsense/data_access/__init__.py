"""The data access boundary: the only way into the client systems (CMS, PAS, DMS).

A separate service (its own container) in front of the synthetic client systems.
Two interfaces, one set of rules:

    REST  /cms /pas /dms   service-to-service: co-pilot service token + the user's token
    MCP   /mcp             interactive clients: the user's token

Every call is authenticated, authorised against the RBAC matrix in code, and
audited (granted or denied) before any record is returned.
"""
