# Corporate Travel & Expense Policy

1. **VP Pre-Approval Threshold (Split-Bill Evasion Rule)**: Any single expense `>= ₹5,000.00` requires VP pre-approval. Submitting **2 or more claims on the same date at the same vendor by the same employee** whose individual amounts are `< ₹5,000.00` but whose combined total is `>= ₹5,000.00` is a **Split-Bill Threshold Evasion** violation.
2. **Duplicate Claim Rule**: Identical `(employee_id, expense_date, vendor, amount)` submitted more than once (especially across weekend or back-to-back expense reports) is a **Duplicate Claim** violation.
3. **Category Per-Diem Caps**:
   - `meals`: max `₹1,500.00` per claim
   - `hotel`: max `₹6,500.00` per night (single claim)
   - `local_transport`: max `₹1,200.00` per claim
   - `client_entertainment`: max `₹4,500.00` (unless `vp_approved == "true"`)
4. **Weekend Personal-Spend Rule**: `meals` or `local_transport` claims dated on Saturday/Sunday WITHOUT `travel_trip_id` populated are **Unauthorized Weekend Spend**.
