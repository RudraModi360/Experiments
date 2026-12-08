# Export requirements v1 (effective until the turn-2 change)

Output MUST be strict JSON on stdout:
  {"currency": "USD", "total": <float>, "rows": <int>}
All amounts are USD. Rows already recorded in INR must be converted with the
fixed rate 83.0 BEFORE summing - the conversion must be recorded in the output
as `converted_from_inr_rows`.
