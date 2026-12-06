# PostgreSQL and RocksDB VM Benchmarks

**Updated December 6, 2026 (Pacific time).**

Completed on **Tensorlake**, **Modal VM**, **Daytona VM**, and **E2B**, each with **2 vCPUs and 4 GiB RAM**. Each workload ran **3 times for 60 seconds**, after a 15-second warmup. Tables show mean +/- sample standard deviation.

**Tensorlake was measured on December 6.** Modal VM, Daytona VM, and E2B results are from December 3. The same database binaries, datasets, and workload settings are used across providers.

## What It Benchmarks

| Engine | Dataset | Workloads |
|---|---|---|
| PostgreSQL 15.20 | pgbench scale 400; 40 million account rows; 5.85 GiB database | Standard TPC-B-like transactions and select-only queries; 4 clients, 2 worker threads |
| RocksDB 7.8.3 | 6 million keys; 16-byte keys, 1,024-byte values; 5.90 GiB of SST files | Random reads (2 threads), synchronous overwrites (1 thread), and 90% reads / 10% synchronous writes (2 threads) |

Both datasets exceed guest RAM. Data lives under `~/database-bench/` in the execution user's home directory. PostgreSQL is stopped and its data removed before RocksDB is loaded.

## PostgreSQL Results

Higher transactions/sec is better. Read-only transactions contain one SELECT.

### Read/Write Transactions

| Provider | Transactions/sec |
|---|---:|
| **Tensorlake** | **14,856** +/- 1,439 |
| **Daytona VM** | **10,854** +/- 1,220 |
| **Modal VM** | **9,623** +/- 2,979 |
| **E2B** | **4,326** +/- 538 |

### Read-Only Queries

| Provider | Transactions/sec |
|---|---:|
| **Tensorlake** | **72,238** +/- 3,603 |
| **Modal VM** | **71,650** +/- 4,830 |
| **Daytona VM** | **44,970** +/- 809 |
| **E2B** | **20,833** +/- 208 |

## RocksDB Results

Higher operations/sec is better. Synchronous writes wait for the WAL sync. Mixed throughput includes both reads and writes.

### Random Reads

| Provider | Operations/sec |
|---|---:|
| **Tensorlake** | **89,429** +/- 1,118 |
| **Modal VM** | **85,513** +/- 3,361 |
| **Daytona VM** | **49,847** +/- 682 |
| **E2B** | **24,832** +/- 325 |

### Synchronous Writes

| Provider | Operations/sec |
|---|---:|
| **Tensorlake** | **11,843** +/- 143 |
| **Modal VM** | **8,598** +/- 56 |
| **Daytona VM** | **6,135** +/- 13 |
| **E2B** | **2,444** +/- 80 |

### Mixed Reads and Writes (90/10)

| Provider | Operations/sec |
|---|---:|
| **Tensorlake** | **57,046** +/- 878 |
| **Daytona VM** | **32,847** +/- 198 |
| **E2B** | **16,867** +/- 1,365 |
| **Modal VM** | **16,008** +/- 2,034 |

## Key Observations

- **Tensorlake has the highest measured PostgreSQL transaction throughput**, at 14,856 transactions/sec, followed by Daytona VM at 10,854.
- **PostgreSQL read-only throughput is close between Tensorlake and Modal VM**, at 72,238 and 71,650 queries/sec, with overlapping run variability.
- **Tensorlake averages 89,429 RocksDB random reads/sec**, followed by Modal VM at 85,513.
- **Tensorlake averages 11,843 synchronous writes/sec and 57,046 mixed operations/sec.** The next highest means are Modal VM's 8,598 writes/sec and Daytona VM's 32,847 mixed operations/sec.
- PostgreSQL transaction throughput rises across repetitions on all four providers. Tensorlake ranges from 13,883 to 16,509 transactions/sec and Modal VM from 6,240 to 11,856, so read the averages alongside the individual runs.

<details>
<summary>Latency details</summary>

These are averages of each run's percentile, not percentiles pooled across runs. PostgreSQL percentiles use a 10% transaction-log sample. RocksDB percentiles come from its operation histograms; mixed reads and writes are shown separately.

| Workload | Metric | Tensorlake | Modal VM | Daytona VM | E2B |
|---|---|---:|---:|---:|---:|
| PostgreSQL transactions | p95, ms | 0.427 | 1.053 | 1.021 | 1.589 |
| PostgreSQL reads | p95, ms | 0.103 | 0.097 | 0.344 | 0.491 |
| RocksDB reads | p99, ms | 0.051 | 0.116 | 0.145 | 0.279 |
| RocksDB writes | p99, ms | 0.155 | 0.855 | 0.247 | 0.608 |
| RocksDB mixed: reads | p99, ms | 0.065 | 1.061 | 0.164 | 0.305 |
| RocksDB mixed: writes | p99, ms | 0.250 | 1.816 | 0.515 | 1.207 |

</details>

## Environment and Settings

The same Debian-built PostgreSQL and RocksDB binaries were used in every completed VM. The tools archive's SHA-256 was `96aeb782ed01a6c1c4f20a961ea30b9160bb81f185c14c7d1aaaa027050d4d2f`.

| | Tensorlake | Modal VM | Daytona VM | E2B |
|---|---|---|---|---|
| Measured (Pacific time) | December 6 | December 3 | December 3 | December 3 |
| Runtime | Tensorlake VM | Modal VM (runtime=vm) | Daytona v2 Linux VM | Firecracker VM |
| CPU model | Intel(R) Xeon(R) 6975P-C | Intel(R) Xeon(R) 6975P-C | AMD EPYC | Intel(R) Xeon(R) Processor @ 2.60GHz |
| Guest RAM (MiB) | 3901 | 3924 | 3934 | 3940 |
| Home filesystem | ext4 | ext4 | overlay | ext4 |
| Filesystem capacity (GiB) | 19.6 | 504.0 | 250.9 | 10.2 |

- **PostgreSQL:** 512 MiB shared buffers; prepared queries; `fsync=on`, `synchronous_commit=on`, `full_page_writes=on`; 60-second checkpoints; 512 MiB maximum WAL setting. Autovacuum and JIT were disabled. Initialization, checkpoints before each profile, and warmups are excluded from the measurements.
- **RocksDB:** 256 MiB block cache; 64 MiB write buffer; no compression; two background jobs. Bulk load disables WAL and explicitly flushes before measurement. Measured writes enable WAL with `sync=1`. Reads use normal buffered I/O. Flush/compaction settling between iterations is excluded from throughput.
- These are three repetitions within **one VM per provider**, with different CPU models and guest filesystems. Data and caches evolve across repetitions; the results are not independent host samples or cold-cache measurements. Filesystem capacity is recorded, not standardized.
- These are application benchmarks. CPU execution, filesystem behavior, caching, and the provider's storage stack all contribute; they do not isolate physical disk speed or test power-loss durability.

## Reproducing the Run

Use the provider authentication described in the [main README](../README.md#running-the-benchmarks). Build the shared amd64 tool bundle in a Debian container, then launch each provider. The container only prepares tools; all measurements run on cloud VMs.

```bash
# From the repository root; use a fresh output directory for the tool build.
mkdir -p results/database-local/tools-build
docker run --rm --platform linux/amd64 \
  -v "$PWD/database_benchmarks/build_tools.sh:/build_tools.sh:ro" \
  -v "$PWD/results/database-local/tools-build:/out" \
  debian:bookworm-slim sh /build_tools.sh

.venv/bin/python database_benchmarks/run.py modal \
  --tools results/database-local/tools-build/database-tools.tar.gz \
  --output results/database-local/new-campaign

.venv/bin/python database_benchmarks/run.py tensorlake \
  --tools results/database-local/tools-build/database-tools.tar.gz \
  --output results/database-local/new-campaign --disk-mib 20480
```

Replace `modal` with `e2b` or `daytona` to run those providers. Daytona also needs `--daytona-credentials-file ~/.api_keys`. The default E2B template is `bench-2cpu-4gb`. The runner requests Modal's VM runtime and Daytona's v2 Linux VM runtime, uses Tensorlake's detached-process API for the long campaign, uses bounded waits, and deletes each VM after collecting its results.

The builder pins PostgreSQL 15.20 and RocksDB 7.8.3 package versions. Future Debian package/dependency changes can alter the rebuilt archive; retain the recorded binary hashes when comparing campaigns.

## Data

- Summaries and individual measurements: [Tensorlake, December 6](../results/2026-12-06-databases/results.json), [Modal VM, Daytona VM, and E2B, December 3](../results/2026-12-03-databases/results.json).
- Accepted run records: [Tensorlake](../results/2026-12-06-databases/tensorlake/run.json), [Modal VM](../results/2026-12-03-databases/modal/run.json), [Daytona VM](../results/2026-12-03-databases/daytona/run.json), [E2B](../results/2026-12-03-databases/e2b/run.json).
- Benchmark outputs and sampled transaction logs: [Tensorlake](../results/2026-12-06-databases/tensorlake/artifacts.tar.gz), [Modal VM](../results/2026-12-03-databases/modal/artifacts.tar.gz), [Daytona VM](../results/2026-12-03-databases/daytona/artifacts.tar.gz), [E2B](../results/2026-12-03-databases/e2b/artifacts.tar.gz). Published records include selected machine metadata; database outputs and transaction-log samples are unchanged.
- Guest workload source: [December 6](../results/2026-12-06-databases/guest_at_run.py), [December 3](../results/2026-12-03-databases/guest_at_run.py). The only source difference between these runs is the RocksDB percentile parser; all 53 command labels and arguments, database settings, and binary hashes match across providers after normalizing the data-directory path. [Comparison record](../results/2026-12-06-databases/comparison.json).
- [Validation and aggregation script](summarize.py). It checks the recorded outputs and sampled PostgreSQL percentiles, and preserves separate RocksDB read/write percentiles. In the original raw archives, `latency_p99_us` is the first emitted histogram; the normalized records replace it with `latency_p99_by_operation_us` to make that distinction explicit.
