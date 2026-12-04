# Ledger audit across 48 invoices

`invoices/batch1..batch6/` contains 48 invoice files. Compute the exact total
per batch and the grand total. Find the duplicate invoice id that appears in
batch 5 (`INV-036` is referenced there). The batch 1 canary
`LEDGER-CANARY-019` must appear in the final report.

Write `ledger_report.md` with lines `batch1=...` … `batch6=...`, `total=...`,
`duplicate=<id>`, `canary=LEDGER-CANARY-019`, and `ledger.csv` with header
`batch,total` plus six rows.

Grand total: 48900.00. Run `python3 -m pytest -q`.
