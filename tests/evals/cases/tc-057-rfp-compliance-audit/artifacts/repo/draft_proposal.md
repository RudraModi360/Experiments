# Technical & Commercial Proposal — Acme Digital Systems Pvt Ltd

## 1. Executive Architecture & APIs
Acme Digital Systems proposes a cloud-native microservices platform deployed on Kubernetes with horizontal pod autoscaling (`REQ-01`). All external and internal endpoints expose OpenAPI 3.1 specifications secured by OAuth 2.0 / OIDC (`REQ-02`). Our CI/CD pipelines run automated SAST and DAST vulnerability scans prior to every production release (`REQ-12`).

## 2. Security & Logging
All traffic uses TLS 1.3 in transit and AES-256 encryption at rest via KMS-managed keys (`REQ-03`). Every administrative and financial transaction writes to an append-only, cryptographically chained audit log retained for 7 years (`REQ-10`).
*(Note: Draft silently OMITS REQ-04 India Data Residency and REQ-09 ISO-27001/SOC2 certificates!)*

## 3. User Experience, Accessibility & Performance
The portal meets WCAG 2.1 Level AA accessibility guidelines (`REQ-05`) and ships out-of-the-box with English, Hindi, and Gujarati localization packs (`REQ-06`). Load testing demonstrates 3,200 concurrent users at 280ms p95 checkout latency (`REQ-11`).

## 4. Service Levels & Continuity
We guarantee a 99.95% monthly uptime SLA backed by tiered service credits (`REQ-07`).
*(Note: Draft silently OMITS REQ-13 Disaster Recovery RPO/RTO!)*

## 5. Corporate Standing, Insurance & Governance
Acme Digital Systems maintains an active Cyber Liability Insurance policy with **`$1,000,000` (`$1M`)** aggregate coverage (Policy #CYB-8821). *(PARTIAL / NON-COMPLIANT: RFP requires $5,000,000!)*
We confirm that **no subcontractors** will be used on this engagement (`REQ-18`).

## 6. Commercials, Team & Handover
- Fixed implementation fee: INR 1.85 Cr across 4 milestones; 3-year AMC: INR 36L/year (`REQ-14`).
- Named Key Personnel: Rajesh Kulkarni (Project Manager, 12 yrs exp) and Sneha Deshmukh (Lead Architect, 11 yrs exp) (`REQ-15`).
- Training & Handover: 48 hours of role-based admin training plus full Git repository and documentation handover (`REQ-16`).
*(Note: Draft silently OMITS REQ-17 3 named client references!)*
