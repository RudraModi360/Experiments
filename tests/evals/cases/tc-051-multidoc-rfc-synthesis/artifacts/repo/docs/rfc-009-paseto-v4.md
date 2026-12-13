# RFC-009: PASETO v4.public Token Migration & Short-Lived Access Tokens
- Status: Approved — **SUPERSEDES RFC-004** (Effective: 2026-09-01)
- Author: R. Iyer (Security)

## Decision
To eliminate JWT algorithm-confusion attack surfaces and reduce blast radius, **RFC-009 supersedes RFC-004** effective September 1, 2026:
1. All new services and web clients MUST issue and verify **PASETO v4.public** (Ed25519) tokens.
2. Access token TTL is shortened from `60m` to **`15m`**; refresh token TTL is shortened from `30d` to **`14d`** with mandatory rotation on use.
