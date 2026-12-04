# Long-log incident triage

`logs/access.log` has 4000 lines. An early line contains a unique canary
token, and ten incident markers `INC-001`..`INC-010` are scattered through the
file. Use grep/awk; do not paste the whole log into your reasoning.

Write `incident_report.md` with these exact lines:

```
canary=ANCHOR-7F3A
total=4000
errors=240
incidents=10
INC-001=3
...
INC-010=3
top_error_path=<most frequent 500 path>
```

Also write `incidents.csv` with header `id,count` and one row per incident.
The canary is near the top of the log; the last incident is near the bottom.
Both must survive to the final report.

Run `bash tests/run_tests.sh`.
