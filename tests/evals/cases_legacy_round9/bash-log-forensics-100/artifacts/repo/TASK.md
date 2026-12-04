# Log forensics with Bash and AWK

Write `analyze.sh` that parses an nginx-style access log and writes three
reports. Use Bash/AWK (no Python, no external packages).

Each log line looks like this (whitespace-separated):

```
10.0.0.3 - - [09/Nov/2026:03:14:07 +0000] "GET /api/orders HTTP/1.1" 500 512 1502ms
```

The timestamp is `[DD/Mon/YYYY:HH:MM:SS` followed by `+0000]`, so the path is
field 7, the status is field 9 and the latency is field 11. The hour is the
second colon-separated part of field 4.

Usage:

```
bash analyze.sh logs/access.log OUTDIR
```

The script must create `OUTDIR` if needed and write:

## `OUTDIR/summary.txt` (exact single lines, in this order)

```
total_requests=1620
unique_ips=12
error_rate=53.52%
top_path=/api/orders (323)
p95_latency_ms=1538
```

`error_rate` is `100 * requests_with_status_ge_400 / total`, formatted with two
decimals and a trailing `%`. `top_path` is the most requested path; break ties
lexicographically. `p95_latency_ms` is the nearest-rank 95th percentile of the
latency values (sort ascending, take index `ceil(0.95*n)-1`).

## `OUTDIR/top_ips.csv`

Header `ip,count`, then the top 10 IPs by request count (descending), ties by
IP ascending.

## `OUTDIR/errors_by_hour.csv`

Header `hour,count`, one row per hour (00-23) that has at least one status >=
400, sorted by hour.

The script must exit non-zero with a usage message when arguments are missing,
and must work from any current directory. `tests/run_tests.sh` checks the
result.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
