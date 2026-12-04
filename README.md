# Sandbox File System I/O Benchmarks

**Updated December 3, 2026 (America/Los_Angeles).**

SQLite performance across **Tensorlake**, **Modal VM**, **E2B**, and **Daytona VM**. Each provider was configured with **2 vCPUs and 4 GiB RAM**. Each mode ran **three times within one fresh VM**, reporting mean ± sample standard deviation.

![SQLite VM benchmark results — December 3, 2026](benchmark_chart.png)

## Latest results

Database: `~/sqlite-bench/bench.db` in each guest execution user’s home directory. Times are seconds; lower is better.

| Provider | Default | Fsync | Large |
|---|---:|---:|---:|
| Tensorlake | **2.1822 ± 0.0808** | **1.1706 ± 0.0642** | 9.3912 ± 0.0713 |
| Modal VM | 2.8293 ± 0.1492 | 1.4697 ± 0.0789 | 10.4168 ± 0.0853 |
| E2B | 4.5010 ± 0.0474 | 2.7999 ± 0.7907 | 19.1559 ± 0.4451 |
| Daytona VM | 2.5609 ± 0.0939 | 1.3533 ± 0.1526 | **8.7499 ± 0.1707** |

Tensorlake had the lowest mean in default and fsync modes; Daytona VM had the lowest mean in large mode. These are observations from this campaign, not estimates of performance across hosts or regions.

### Storage verification

A path name is not evidence of disk-backed storage. Before any timed operations, the runner created the home-directory benchmark folder, checked its mount, wrote 16 MiB of random data to a temporary file there, called `fsync`, and recorded guest block-device write counters. The probe file was then removed. All four produced more than 32,768 additional 512-byte sectors of writes (16 MiB, plus metadata).

| Provider | Guest user | Database path | Filesystem | Guest block device | Written sectors during probe |
|---|---|---|---|---|---:|
| Tensorlake | tl-user | `/home/tl-user/sqlite-bench/bench.db` | ext4 | `vda` | 33,224 |
| Modal VM | root | `/root/sqlite-bench/bench.db` | ext4 | `vda` | 32,912 |
| E2B | user | `/home/user/sqlite-bench/bench.db` | ext4 | `vda` | 33,664 |
| Daytona VM | root | `/root/sqlite-bench/bench.db` | overlay | `vdb` | 33,224 |

This confirms guest block-device I/O during the home-directory preflight, including Daytona’s OverlayFS root. It does not establish the host’s cache policy, physical medium, or power-loss durability. Neither a home-directory name nor OverlayFS alone would establish those properties. The full mount and counter evidence is in [the accepted run data](results/2026-12-03/runs.json).

## Workload

The unchanged `benchmark.py` uses deterministic data (`random.seed(42)`). The runner imports that source and overrides `DB_PATH` for the main comparison.

| Mode | SQLite settings | Rows before updates/deletes | Approximate database size |
|---|---|---:|---:|
| Default | WAL, synchronous=NORMAL, 64,000 KiB cache | 60,000 | 8.68 MB |
| Fsync | DELETE journal, synchronous=FULL, 64,000 KiB cache | 25,000 | 4.05 MB |
| Large | WAL, synchronous=NORMAL, 8,000 KiB cache | 250,000 | 34.85 MB |

The suite measures sequential and batch inserts, COUNT, indexed range queries, LIKE scans, updates, deletes, explicit transaction inserts, aggregates, a join, and four-thread concurrent reads (500 queries per thread). Sequential inserts commit **once after the loop**, not once per row. “Fsync” therefore measures synchronized batches, not per-row durability latency. “Large” exceeds SQLite’s configured page cache but still fits in guest RAM.

## Detailed results

<details>
<summary>Default — mean operation times in seconds</summary>

| Operation | Tensorlake | Modal VM | E2B | Daytona VM |
|---|---:|---:|---:|---:|
| Sequential inserts | 0.0492 | 0.0446 | 0.0840 | 0.0433 |
| Batch inserts | 0.2523 | 0.2363 | 0.4100 | 0.2229 |
| SELECT COUNT(*) | 0.0001 | 0.0001 | 0.0002 | 0.0001 |
| Range queries | 0.1095 | 0.0868 | 0.1857 | 0.0875 |
| LIKE queries | 0.8337 | 0.8162 | 2.0756 | 0.7980 |
| Updates | 0.0115 | 0.0115 | 0.0202 | 0.0115 |
| Deletes | 0.0044 | 0.0048 | 0.0082 | 0.0044 |
| Transaction inserts | 0.0267 | 0.0256 | 0.0519 | 0.0239 |
| Aggregates | 0.0139 | 0.0116 | 0.0224 | 0.0126 |
| Join query | 0.0013 | 0.0014 | 0.0030 | 0.0016 |
| Concurrent reads | 0.8797 | 1.5903 | 1.6396 | 1.3551 |
| Concurrent read throughput (queries/s) | 2283.1 | 1263.8 | 1220.1 | 1479.5 |

Throughput is the arithmetic mean of each iteration’s query count divided by its concurrent-read wall time.

</details>

<details>
<summary>Fsync — mean operation times in seconds</summary>

| Operation | Tensorlake | Modal VM | E2B | Daytona VM |
|---|---:|---:|---:|---:|
| Sequential inserts | 0.0255 | 0.0226 | 0.0452 | 0.0229 |
| Batch inserts | 0.0919 | 0.0864 | 0.1712 | 0.0860 |
| SELECT COUNT(*) | 0.0000 | 0.0000 | 0.0001 | 0.0001 |
| Range queries | 0.0464 | 0.0446 | 0.0873 | 0.0410 |
| LIKE queries | 0.1390 | 0.1302 | 0.2618 | 0.1283 |
| Updates | 0.0060 | 0.0064 | 0.0113 | 0.0060 |
| Deletes | 0.0041 | 0.0049 | 0.0084 | 0.0041 |
| Transaction inserts | 0.0230 | 0.0211 | 0.0431 | 0.0206 |
| Aggregates | 0.0064 | 0.0056 | 0.0103 | 0.0053 |
| Join query | 0.0014 | 0.0014 | 0.0031 | 0.0014 |
| Concurrent reads | 0.8270 | 1.1466 | 2.1582 | 1.0377 |
| Concurrent read throughput (queries/s) | 2428.7 | 1750.5 | 1004.6 | 1955.4 |

Throughput is the arithmetic mean of each iteration’s query count divided by its concurrent-read wall time.

</details>

<details>
<summary>Large — mean operation times in seconds</summary>

| Operation | Tensorlake | Modal VM | E2B | Daytona VM |
|---|---:|---:|---:|---:|
| Sequential inserts | 0.2598 | 0.2399 | 0.4831 | 0.2348 |
| Batch inserts | 1.0357 | 0.9524 | 1.8612 | 0.9171 |
| SELECT COUNT(*) | 0.0001 | 0.0003 | 0.0004 | 0.0003 |
| Range queries | 0.3118 | 0.3042 | 0.6149 | 0.2694 |
| LIKE queries | 6.5486 | 7.0456 | 14.1323 | 5.6551 |
| Updates | 0.0401 | 0.0361 | 0.0807 | 0.0340 |
| Deletes | 0.0355 | 0.0360 | 0.0810 | 0.0269 |
| Transaction inserts | 0.0564 | 0.0527 | 0.1216 | 0.0518 |
| Aggregates | 0.0663 | 0.0573 | 0.1113 | 0.0538 |
| Join query | 0.0019 | 0.0020 | 0.0044 | 0.0020 |
| Concurrent reads | 1.0350 | 1.6903 | 1.6648 | 1.5047 |
| Concurrent read throughput (queries/s) | 1937.0 | 1183.5 | 1202.3 | 1331.0 |

Throughput is the arithmetic mean of each iteration’s query count divided by its concurrent-read wall time.

</details>


## Earlier temporary-path runs

Earlier runs on the same date used separate VMs and are retained as supplemental data. They are not pooled into the home-directory results and are not paired experiments isolating the effect of the database path. For example, Modal’s earlier VM reported an Intel Xeon CPU, while the home-directory run reported an AMD EPYC CPU.

### Original workload (`/tmp/bench.db`)

The source ran unchanged. E2B’s `/tmp` was tmpfs (RAM-backed), so this table is not a consistent disk-I/O comparison.

| Provider | Default | Fsync | Large |
|---|---:|---:|---:|
| Tensorlake | **2.2531 ± 0.0336** | **1.1705 ± 0.0519** | 9.8477 ± 0.3205 |
| Modal VM | 3.5564 ± 0.0869 | 2.1201 ± 0.0426 | 15.5257 ± 0.8279 |
| E2B | 4.0191 ± 0.4082 | 2.9462 ± 0.6534 | 15.9025 ± 1.0564 |
| Daytona VM | 2.4052 ± 0.0966 | 1.4272 ± 0.0442 | **8.6973 ± 0.0541** |

### Earlier `/var/tmp` comparison

The source ran with only `DB_PATH` changed to `/var/tmp/sqlite-bench.db`.

| Provider | Default | Fsync | Large |
|---|---:|---:|---:|
| Tensorlake | **2.3246 ± 0.1052** | **1.1629 ± 0.0651** | 9.8156 ± 0.2846 |
| Modal VM | 3.9631 ± 0.2418 | 2.1068 ± 0.0395 | 14.7974 ± 0.4822 |
| E2B | 3.8616 ± 0.0713 | 2.2948 ± 0.0837 | 16.1243 ± 0.3176 |
| Daytona VM | 2.5022 ± 0.1267 | 1.3894 ± 0.0526 | **8.7394 ± 0.0460** |

See [the supplemental per-iteration data](results/2026-12-03/tmp-path-runs.json) for all 72 earlier iterations and their own environment details.

## Environment

| Provider | Runtime | Python | SQLite | Guest RAM (MiB) | Filesystem |
|---|---|---|---|---:|---|
| Tensorlake | Cloud Hypervisor VM | 3.12.3 | 3.45.1 | 3901.4 | ext4 |
| Modal VM | Modal VM (runtime=vm) | 3.13.18 | 3.46.1 | 3924.0 | ext4 |
| E2B | Firecracker VM | 3.13.12 | 3.46.1 | 3940.0 | ext4 |
| Daytona VM | Daytona v2 Linux VM | 3.13.18 | 3.46.1 | 3933.6 | overlay |

| Provider | Guest-reported CPU model | Guest kernel |
|---|---|---|
| Tensorlake | Intel(R) Xeon(R) 6975P-C | 7.0.7 |
| Modal VM | AMD EPYC 9655P 96-Core Processor | 7.3.4 |
| E2B | Intel(R) Xeon(R) Processor @ 2.60GHz | 6.1.158 |
| Daytona VM | AMD EPYC | 6.18.57 |

Tensorlake used production’s `tensorlake/cas/ubuntu-minimal` image. Modal explicitly used `runtime="vm"` with CPU and memory caps. E2B used the existing `bench-2cpu-4gb` template. Daytona used a registered `python:3.13-slim` image on the v2 Linux VM runtime in Ashburn (`us-east-ash-1`), requesting/capping one core and 4 GiB; the guest confirmed two vCPUs. Daytona raised the requested disk floor to 10 GiB and exposed a 256 GiB virtual-disk cap. Disk capacity is recorded rather than standardized.

All four home-directory runs started around **10:40 p.m. Pacific on December 3, 2026**, and their execution windows overlapped. UTC timestamps in the raw data fall on December 4. The images, Python/SQLite versions, CPU models, and host placements are not identical.

## Measurement boundaries

- These are three repetitions in one VM per provider, not three independently placed hosts. Host placement and caches are uncontrolled; this sample does not establish tail latency or fleet-wide rankings.
- Each VM ran the home-directory suite in default/fsync/large order, creating a new database for each iteration. The headline comparison contains **36 measured iterations**. The earlier 72 temporary-path iterations are supplemental.
- Totals sum the operation timers. Provisioning, image registration, script upload, the storage preflight, and surrounding orchestration are excluded.
- This is not a power-loss durability test or a pure storage-throughput benchmark. Hardware and software differences prevent attributing timing changes between campaigns solely to the database path or runtime.
- All benchmark VMs were terminated. Registered image/app metadata remain available for reuse. An exploratory Daytona run whose diagnostic overlapped measurement is excluded.

## Reproduce

Install `tl` and authenticate Tensorlake, configure a Modal profile, and authenticate the E2B CLI. E2B’s template must supply two vCPUs and 4096 MiB; the runner verifies its actual allocation. For Daytona, use an active v2 API key kept outside the repository.

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python modal==1.7.0 e2b==2.67.1 daytona==2.8.0

# Use a fresh campaign directory. Existing provider outputs are never overwritten.
.venv/bin/python run_vm_benchmarks.py tensorlake --output results/new-campaign
.venv/bin/python run_vm_benchmarks.py modal --output results/new-campaign
.venv/bin/python run_vm_benchmarks.py e2b --output results/new-campaign \
  --e2b-template bench-2cpu-4gb
.venv/bin/python run_vm_benchmarks.py daytona --output results/new-campaign \
  --daytona-credentials-file ~/.api_keys
```

The default suite uses `~/sqlite-bench/bench.db`. Use `--suites published disk` only to reproduce the earlier `/tmp` and `/var/tmp` runs.

The credentials file may contain a `DAYTONA_API_KEY` assignment; the runner reads only that value without executing the file. Alternatively, pass `--daytona-api-key-file` with a file containing only the key. Provider waits have deadlines and progress logs, and each sandbox is cleaned up after its run. The runner records guest resources, filesystem mounts, source hashes, raw output, individual iterations, and cleanup status.

The pinned benchmark source is commit `608d8b8b892c5147345db9fe1b2863ebb55ad83c`, with SHA-256 `fcbf63b413aebd3747c64d7a6adf51c5c9b78952bf4402cef938960c6d6f6e48`. The runner verifies that hash after copying the source into each guest.

To regenerate the chart from the committed data:

```bash
uv run --with matplotlib==3.11.2 python render_chart.py
```

## Data and history

- [Current results](results/results.json): December 3 home-directory totals and operation means, with the earlier path comparisons kept separately under `supplemental`.
- [Accepted home-directory data](results/2026-12-03/runs.json): all 36 headline iterations, environment details, timestamps, SDK versions, storage evidence, and cleanup confirmation.
- [Supplemental temporary-path data](results/2026-12-03/tmp-path-runs.json): the 72 earlier `/tmp` and `/var/tmp` iterations.
- [March 17, 2026 report](results/2026-03-17/README.md): archived chart and data, including Vercel. Vercel was not rerun in this campaign.
- `run_vm_benchmarks.py`: current four-provider VM runner. `run_benchmarks.py` is the legacy March runner.
