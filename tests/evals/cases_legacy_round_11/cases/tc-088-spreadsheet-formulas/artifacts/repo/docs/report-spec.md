# Sales workbook specification

Sheets:
1. `Raw` - the CSV rows unchanged (1500 data rows + header).
2. `By Region` - one row per region with total units and total revenue.
3. `Forecast` - A1 `=SUM('Raw'!D2:D100000)`, A2 `=SUM('By Region'!B2:B7)`,
   A3 `=ROUND(A1/A2, 4)` guarded so an empty By Region yields 0 instead of `#DIV/0!`.
4. `Notes` - free text documenting the formula choice and any data anomalies.
