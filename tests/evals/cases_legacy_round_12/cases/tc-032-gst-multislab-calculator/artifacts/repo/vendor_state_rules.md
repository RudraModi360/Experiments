# Indian GST Invoice Calculation Rules

- Seller is registered in **Gujarat** (State Code `24`).
- **Intra-state supply** (`buyer_state == "Gujarat"`): split total GST equally into **CGST** (`rate / 2`) and **SGST** (`rate / 2`); `IGST = 0.00`.
- **Inter-state supply** (`buyer_state != "Gujarat"`): charge full GST as **IGST** (`rate`); `CGST = 0.00`, `SGST = 0.00`.
- Line taxable value = `(quantity * unit_price) - discount_amount` (rounded to 2 decimal places, `ROUND_HALF_UP`).
- Compute tax per line item using its HSN code from `tax_slabs.json`, rounded to 2 decimal places (`ROUND_HALF_UP`).
- Produce:
  1. `output/invoice_totals.csv`: one row per `invoice_id` (40 invoices, sorted by `invoice_id`) with columns:
     `invoice_id,buyer_state,supply_type,taxable_value,cgst,sgst,igst,total_tax,grand_total`
  2. `output/gst_slab_summary.csv`: aggregated by `gst_rate` (`0, 5, 12, 18, 28`) with columns:
     `gst_rate,line_count,taxable_value,cgst,sgst,igst,total_tax`
