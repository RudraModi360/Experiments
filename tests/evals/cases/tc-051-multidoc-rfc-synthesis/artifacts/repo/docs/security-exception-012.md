# Security Exception SEC-EXC-012: Mobile App v1.x Legacy JWT Bridge
- Status: Active Temporary Exception (Expires: 2027-01-31)
- Approved By: CISO & R. Iyer

## Scope
Legacy mobile clients (`iOS/Android < v2.0`) cannot parse PASETO v4.public tokens until forced upgrade completes. The `mobile-auth-bridge` service is granted a **temporary exception to RFC-009** to accept RS256 JWTs **ONLY** for mobile app versions `< 2.0`, subject to a tightened `15m` access TTL (no 60m tokens allowed). Exception auto-expires on **2027-01-31**.
