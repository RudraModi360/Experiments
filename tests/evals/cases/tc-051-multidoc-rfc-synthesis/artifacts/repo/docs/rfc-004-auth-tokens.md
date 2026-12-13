# RFC-004: Stateless API Authentication (RS256 JWT)
- Status: Approved (2025-06-18)
- Author: R. Iyer (Security)

## Decision
All external and internal APIs will authenticate via RS256-signed JWTs (`access_ttl = 60m`, `refresh_ttl = 30d`) validated against `/.well-known/jwks.json`. Symmetric HS256 tokens are prohibited.
