# Sandbox File System I/O Benchmarks

**December 3, 2026**

Benchmarks SQLite performance across four sandbox providers: **Tensorlake**, **Daytona VM**, **Modal VM**, and **E2B**.

All sandboxes were configured with **2 vCPUs and 4 GiB RAM**. Each benchmark was run **3 times** within one fresh VM per provider, reporting mean +/- standard deviation. The database is stored at `~/sqlite-bench/bench.db` in each guest user's home directory.

![SQLite Benchmark Results — December 3, 2026](benchmark_chart.png)

Additional workloads: [PostgreSQL and RocksDB VM benchmarks](database_benchmarks/README.md).

## What It Benchmarks

The benchmark script (`benchmark.py`) runs 11 SQLite operations with deterministic data (`random.seed(42)`) across three modes:

| Mode | Description |
|---|---|
| **Default** | WAL mode, synchronous=NORMAL, ~64 MB cache, 60k rows (8.68 MB) |
| **Fsync** | synchronous=FULL, DELETE journal mode, 25k rows (4.05 MB) |
| **Large** | WAL mode, synchronous=NORMAL, ~8 MB cache, 250k rows (34.85 MB) |

| Operation | Description |
|---|---|
| Sequential inserts | Single-row INSERTs, one commit after the loop |
| Batch inserts | `executemany` INSERT |
| SELECT COUNT(*) | Full table count |
| Range queries | `WHERE value BETWEEN ? AND ?` with index |
| LIKE queries | `WHERE name LIKE ?` (full scan) |
| Updates | Single-row UPDATEs by name |
| Deletes | Single-row DELETEs by name |
| Transaction inserts | INSERTs within explicit BEGIN/COMMIT |
| Aggregates | AVG, MIN, MAX, SUM + GROUP BY |
| Join query | Two-table JOIN with WHERE filter |
| Concurrent reads | 4 threads × 500 range queries each |

Fsync mode commits batches, rather than syncing every row. Large mode exceeds SQLite's page cache but still fits in guest RAM.

## Results

Providers are ranked by total time in each mode. **Lower times are better; higher reads q/s are better.** Reads q/s is the mean throughput across the three iterations.

### Default Mode (WAL, 60k rows, 8.68 MB)

| Provider | Total Time | Concurrent Reads | Reads q/s |
|---|---|---|---|
| **Tensorlake** | **2.18s** +/- 0.08s | 0.88s | 2283 q/s |
| **Daytona VM** | **2.56s** +/- 0.09s | 1.36s | 1480 q/s |
| **Modal VM** | **2.83s** +/- 0.15s | 1.59s | 1264 q/s |
| **E2B** | **4.50s** +/- 0.05s | 1.64s | 1220 q/s |

Relative speed (longer is faster):

```
Tensorlake  ██████████████████████████████  2.18s
Daytona VM  ██████████████████████████      2.56s
Modal VM    ███████████████████████         2.83s
E2B         ███████████████                 4.50s
```

<details>
<summary>Detailed breakdown (seconds)</summary>

| Benchmark | Tensorlake | Daytona VM | Modal VM | E2B |
|---|---|---|---|---|
| Sequential inserts | 0.0492 | 0.0433 | 0.0446 | 0.0840 |
| Batch inserts | 0.2523 | 0.2229 | 0.2363 | 0.4100 |
| SELECT COUNT(*) | 0.0001 | 0.0001 | 0.0001 | 0.0002 |
| Range queries | 0.1095 | 0.0875 | 0.0868 | 0.1857 |
| LIKE queries | 0.8337 | 0.7980 | 0.8162 | 2.0756 |
| Updates | 0.0115 | 0.0115 | 0.0115 | 0.0202 |
| Deletes | 0.0044 | 0.0044 | 0.0048 | 0.0082 |
| Transaction inserts | 0.0267 | 0.0239 | 0.0256 | 0.0519 |
| Aggregates | 0.0139 | 0.0126 | 0.0116 | 0.0224 |
| Join query | 0.0013 | 0.0016 | 0.0014 | 0.0030 |
| Concurrent reads | 0.8797 | 1.3551 | 1.5903 | 1.6396 |

</details>

### Fsync Mode (synchronous=FULL, DELETE journal, 25k rows, 4.05 MB)

| Provider | Total Time | Concurrent Reads | Reads q/s |
|---|---|---|---|
| **Tensorlake** | **1.17s** +/- 0.06s | 0.83s | 2429 q/s |
| **Daytona VM** | **1.35s** +/- 0.15s | 1.04s | 1955 q/s |
| **Modal VM** | **1.47s** +/- 0.08s | 1.15s | 1751 q/s |
| **E2B** | **2.80s** +/- 0.79s | 2.16s | 1005 q/s |

Relative speed (longer is faster):

```
Tensorlake  ██████████████████████████████  1.17s
Daytona VM  ██████████████████████████      1.35s
Modal VM    ████████████████████████        1.47s
E2B         █████████████                   2.80s
```

<details>
<summary>Detailed breakdown (seconds)</summary>

| Benchmark | Tensorlake | Daytona VM | Modal VM | E2B |
|---|---|---|---|---|
| Sequential inserts | 0.0255 | 0.0229 | 0.0226 | 0.0452 |
| Batch inserts | 0.0919 | 0.0860 | 0.0864 | 0.1712 |
| SELECT COUNT(*) | 0.0000 | 0.0001 | 0.0000 | 0.0001 |
| Range queries | 0.0464 | 0.0410 | 0.0446 | 0.0873 |
| LIKE queries | 0.1390 | 0.1283 | 0.1302 | 0.2618 |
| Updates | 0.0060 | 0.0060 | 0.0064 | 0.0113 |
| Deletes | 0.0041 | 0.0041 | 0.0049 | 0.0084 |
| Transaction inserts | 0.0230 | 0.0206 | 0.0211 | 0.0431 |
| Aggregates | 0.0064 | 0.0053 | 0.0056 | 0.0103 |
| Join query | 0.0014 | 0.0014 | 0.0014 | 0.0031 |
| Concurrent reads | 0.8270 | 1.0377 | 1.1466 | 2.1582 |

</details>

### Large Mode (WAL, 250k rows, 34.85 MB, ~8 MB cache)

| Provider | Total Time | Concurrent Reads | Reads q/s |
|---|---|---|---|
| **Daytona VM** | **8.75s** +/- 0.17s | 1.50s | 1331 q/s |
| **Tensorlake** | **9.39s** +/- 0.07s | 1.03s | 1937 q/s |
| **Modal VM** | **10.42s** +/- 0.09s | 1.69s | 1183 q/s |
| **E2B** | **19.16s** +/- 0.45s | 1.66s | 1202 q/s |

Relative speed (longer is faster):

```
Daytona VM  ██████████████████████████████  8.75s
Tensorlake  ████████████████████████████    9.39s
Modal VM    █████████████████████████       10.42s
E2B         ██████████████                  19.16s
```

<details>
<summary>Detailed breakdown (seconds)</summary>

| Benchmark | Tensorlake | Daytona VM | Modal VM | E2B |
|---|---|---|---|---|
| Sequential inserts | 0.2598 | 0.2348 | 0.2399 | 0.4831 |
| Batch inserts | 1.0357 | 0.9171 | 0.9524 | 1.8612 |
| SELECT COUNT(*) | 0.0001 | 0.0003 | 0.0003 | 0.0004 |
| Range queries | 0.3118 | 0.2694 | 0.3042 | 0.6149 |
| LIKE queries | 6.5486 | 5.6551 | 7.0456 | 14.1323 |
| Updates | 0.0401 | 0.0340 | 0.0361 | 0.0807 |
| Deletes | 0.0355 | 0.0269 | 0.0360 | 0.0810 |
| Transaction inserts | 0.0564 | 0.0518 | 0.0527 | 0.1216 |
| Aggregates | 0.0663 | 0.0538 | 0.0573 | 0.1113 |
| Join query | 0.0019 | 0.0020 | 0.0020 | 0.0044 |
| Concurrent reads | 1.0350 | 1.5047 | 1.6903 | 1.6648 |

</details>

### Key Observations

- **Tensorlake wins default and fsync modes**, at 2.18s and 1.17s respectively.
- **Daytona VM wins large mode**, at 8.75s versus Tensorlake's 9.39s — about 7% less time.
- **Tensorlake has the highest concurrent-read throughput in all three modes**, at 2,283, 2,429, and 1,937 queries/sec.
- **LIKE queries dominate large mode**, accounting for 65–74% of total runtime across providers.

### Environment

| | Tensorlake | Daytona VM | Modal VM | E2B |
|---|---|---|---|---|
| Python | 3.12.3 | 3.13.18 | 3.13.18 | 3.13.12 |
| SQLite | 3.45.1 | 3.46.1 | 3.46.1 | 3.46.1 |
| vCPUs (verified) | 2 | 2 | 2 | 2 |
| Guest RAM (MiB) | 3901 | 3934 | 3924 | 3940 |

Modal explicitly used `runtime="vm"`; Daytona used its v2 Linux VM runtime. Tensorlake and E2B also ran in VMs.

These results cover three repetitions in one VM per provider, with different CPU models and software versions. Totals sum the operation timers and exclude setup. All four runs overlapped on December 3, Pacific time; raw timestamps are recorded in UTC. See the [run data](results/2026-12-03/runs.json) for full environment details.

## Running the Benchmarks

### Prerequisites

Install `tl` and authenticate Tensorlake, configure a Modal profile, and authenticate the E2B CLI. E2B needs a template with 2 vCPUs and 4096 MiB RAM. Daytona needs an active v2 API key stored outside the repository.

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python modal==1.7.0 e2b==2.67.1 daytona==2.8.0
```

### Usage

Use a fresh output directory for each campaign. Each command runs all three modes and cleans up its VM afterward.

```bash
.venv/bin/python run_vm_benchmarks.py tensorlake --output results/new-campaign
.venv/bin/python run_vm_benchmarks.py modal --output results/new-campaign
.venv/bin/python run_vm_benchmarks.py e2b --output results/new-campaign \
  --e2b-template bench-2cpu-4gb
.venv/bin/python run_vm_benchmarks.py daytona --output results/new-campaign \
  --daytona-credentials-file ~/.api_keys
```

### Provider Notes

- **Tensorlake**: Uses the default Ubuntu image.
- **Daytona VM**: Uses a registered `python:3.13-slim` image in Ashburn. One Daytona core exposes two guest vCPUs. The credentials file may contain a `DAYTONA_API_KEY` assignment; it is read without executing the file.
- **Modal VM**: Uses the Python SDK with `runtime="vm"` and CPU/memory caps.
- **E2B**: Uses the existing `bench-2cpu-4gb` template. The runner verifies its resource allocation.

To regenerate the chart from the committed data:

```bash
uv run --with matplotlib==3.11.2 python render_chart.py
```

### Files

- [benchmark.py](benchmark.py): SQLite workload, unchanged from the March benchmark.
- [run_vm_benchmarks.py](run_vm_benchmarks.py): Current four-provider VM runner. `run_benchmarks.py` is the legacy March runner.
- [results/results.json](results/results.json): Current totals and operation means.
- [results/2026-12-03/runs.json](results/2026-12-03/runs.json): All 36 measured iterations and environment details.
- [Earlier temporary-path runs](results/2026-12-03/tmp-path-runs.json): Supplemental data, excluded from the results above. E2B's `/tmp` used tmpfs; all results above use the guest user's home directory.
- [March 17, 2026 report](results/2026-03-17/README.md): Original report, chart, and data. Vercel was not rerun in this campaign.
