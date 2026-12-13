# Support Ticket Triage & Routing Rules

Classify every ticket in `tickets_batch.jsonl` (40 tickets) with:
- `ticket_id`
- `severity`:
  - `SEV-1`: Security breach / unauthorized data access, complete login/SSO outage for an org, or double-billing / payment outage
  - `SEV-2`: Broken webhooks, mobile app crash on checkout, or CSV export timeout blocking daily ops (OR any `VIP` customer reporting a broken workflow)
  - `SEV-3`: Minor UI glitches, single-user password reset, or invoice PDF formatting question
  - `SEV-4`: Feature requests or general how-to documentation questions
- `component`: one of `auth`, `billing`, `webhooks`, `mobile`, `exports`, `product`
- `routing_team`:
  - `auth` -> `Identity-Security` (or `SecOps-Incident` if security/unauthorized access!)
  - `billing` -> `Billing-Ops`
  - `webhooks` -> `Platform-Integrations`
  - `mobile` -> `Mobile-Eng`
  - `exports` -> `Data-Pipeline`
  - `product` -> `Product-Feedback`
