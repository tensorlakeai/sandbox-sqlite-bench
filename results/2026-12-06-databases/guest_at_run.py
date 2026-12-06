#!/usr/bin/env python3
"""Run PostgreSQL and RocksDB workloads inside a disposable benchmark VM."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import pwd
import re
import shutil
import signal
import subprocess
import tarfile
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(UTC).isoformat()


def save(path: Path, data: Any) -> None:
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.replace(path)


def counters() -> dict[str, str]:
    return {
        name: Path("/proc", name).read_text()
        for name in ("diskstats", "stat", "meminfo")
    }


class Campaign:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.root = Path.home() / "database-bench"
        self.root.mkdir(exist_ok=False)
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.tools = self.root / "database-tools"
        self.env = dict(os.environ)
        self.env["LD_LIBRARY_PATH"] = str(self.tools / "lib")
        self.env["LC_ALL"] = "C"
        self.pg = self.tools / "usr/lib/postgresql/15/bin"
        self.pgdata = self.root / "postgres"
        self.socket = self.root / "socket"
        self.record: dict[str, Any] = {
            "started_at": now(),
            "status": "running",
            "phase": "setup",
            "config": vars(args),
            "commands": [],
            "results": {"postgres": {}, "rocksdb": {}},
            "data_directory": str(self.root),
        }
        self.persist()

    def persist(self) -> None:
        save(self.root / "run.json", self.record)

    def run(
        self, label: str, argv: list[str], timeout: int = 180, measured: bool = False
    ) -> str:
        self.record["phase"] = label
        self.persist()
        print(f"{now()} {label}", flush=True)
        stdout_path, stderr_path = (
            self.logs / f"{label}.stdout",
            self.logs / f"{label}.stderr",
        )
        entry: dict[str, Any] = {"label": label, "argv": argv, "started_at": now()}
        if measured:
            entry["before"] = counters()
        started = time.monotonic()
        with stdout_path.open("w") as out, stderr_path.open("w") as err:
            process = subprocess.Popen(
                argv,
                stdout=out,
                stderr=err,
                env=self.env,
                cwd=self.root,
                start_new_session=True,
            )
            heartbeat = started
            while process.poll() is None:
                elapsed = time.monotonic() - started
                if elapsed > timeout:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise TimeoutError(f"{label} exceeded {timeout}s")
                if time.monotonic() - heartbeat >= 20:
                    print(
                        f"{now()} {label}: {elapsed:.0f}s elapsed, limit {timeout}s",
                        flush=True,
                    )
                    heartbeat = time.monotonic()
                time.sleep(0.5)
        entry.update(
            exit_code=process.returncode,
            elapsed_seconds=time.monotonic() - started,
            finished_at=now(),
        )
        if measured:
            entry["after"] = counters()
        self.record["commands"].append(entry)
        self.persist()
        if process.returncode:
            raise RuntimeError(
                f"{label} exit {process.returncode}: {stderr_path.read_text()[-4000:]} {stdout_path.read_text()[-2000:]}"
            )
        return stdout_path.read_text()

    def sql(self, label: str, query: str) -> str:
        return self.run(
            label,
            [
                str(self.pg / "psql"),
                "-h",
                str(self.socket),
                "-d",
                "bench",
                "-At",
                "-c",
                query,
            ],
        )

    def setup(self) -> None:
        bundle = Path(self.args.tools)
        actual = hashlib.sha256(bundle.read_bytes()).hexdigest()
        if actual != self.args.tools_sha256:
            raise RuntimeError("Tools bundle hash mismatch")
        with tarfile.open(bundle) as archive:
            archive.extractall(self.root, filter="data")
        memory = int(Path("/proc/meminfo").read_text().splitlines()[0].split()[1])
        affinity = len(os.sched_getaffinity(0))
        cpu_max = Path("/sys/fs/cgroup/cpu.max")
        quota = cpu_max.read_text() if cpu_max.exists() else None
        if quota and not quota.startswith("max"):
            amount, period = map(int, quota.split())
            affinity = min(affinity, amount / period)
        if affinity != 2 or not 3500 <= memory / 1024 <= 4200:
            raise RuntimeError(
                f"Expected 2 vCPUs / ~4 GiB, got {affinity} CPUs / {memory} KiB"
            )
        mount = subprocess.check_output(
            [
                "findmnt",
                "-J",
                "-T",
                str(self.root),
                "-o",
                "TARGET,SOURCE,FSTYPE,OPTIONS",
            ],
            text=True,
        )
        if json.loads(mount)["filesystems"][0]["fstype"] in ("tmpfs", "ramfs"):
            raise RuntimeError("Home directory is on a memory-backed filesystem")
        if shutil.disk_usage(self.root).free < 9_000_000_000:
            raise RuntimeError("At least 9 GB free space is required")
        self.record["machine"] = {
            "uname": list(platform.uname()),
            "cpuinfo": Path("/proc/cpuinfo").read_text(),
            "meminfo": Path("/proc/meminfo").read_text(),
            "cpu_max": quota,
            "effective_cpus": affinity,
            "mount": json.loads(mount),
            "disk_bytes": dict(
                zip(
                    ("total", "used", "free"), shutil.disk_usage(self.root), strict=True
                )
            ),
            "user": pwd.getpwuid(os.geteuid()).pw_name,
            "home": str(Path.home()),
            "os_release": Path("/etc/os-release").read_text(),
        }
        self.record["software"] = (self.tools / "versions.txt").read_text()
        self.record["binary_hashes"] = (self.tools / "hashes.txt").read_text()
        self.run("postgres-version", [str(self.pg / "postgres"), "--version"])
        self.run("rocksdb-version", [str(self.tools / "usr/bin/db_bench"), "--version"])

    def postgres(self) -> None:
        self.run(
            "pg-initdb",
            [
                str(self.pg / "initdb"),
                "-D",
                str(self.pgdata),
                "-L",
                str(self.tools / "usr/share/postgresql/15"),
                "--no-locale",
                "--encoding=UTF8",
                "--auth=trust",
            ],
            timeout=120,
        )
        self.socket.mkdir()
        (self.pgdata / "postgresql.conf").write_text(
            "\n".join(
                [
                    "listen_addresses = ''",
                    f"unix_socket_directories = '{self.socket}'",
                    "shared_buffers = 512MB",
                    "work_mem = 16MB",
                    "maintenance_work_mem = 256MB",
                    "max_connections = 20",
                    "fsync = on",
                    "synchronous_commit = on",
                    "full_page_writes = on",
                    "checkpoint_timeout = 60s",
                    "max_wal_size = 512MB",
                    "min_wal_size = 80MB",
                    "checkpoint_completion_target = 0.9",
                    "track_io_timing = on",
                    "timezone = 'UTC'",
                    "autovacuum = off",
                    "max_parallel_workers_per_gather = 0",
                    "jit = off",
                ]
            )
            + "\n"
        )
        started = False
        try:
            self.run(
                "pg-start",
                [
                    str(self.pg / "pg_ctl"),
                    "-D",
                    str(self.pgdata),
                    "-l",
                    str(self.logs / "postgres-server.log"),
                    "-w",
                    "-t",
                    "60",
                    "start",
                ],
            )
            started = True
            self.run(
                "pg-createdb",
                [str(self.pg / "createdb"), "-h", str(self.socket), "bench"],
            )
            self.run(
                "pg-load",
                [
                    str(self.pg / "pgbench"),
                    "-h",
                    str(self.socket),
                    "-i",
                    "-s",
                    str(self.args.pg_scale),
                    "bench",
                ],
                timeout=1200,
            )
            size = int(self.sql("pg-size", "SELECT pg_database_size('bench')").strip())
            if (
                size
                <= int(Path("/proc/meminfo").read_text().splitlines()[0].split()[1])
                * 1024
            ):
                raise RuntimeError("PostgreSQL database must exceed guest RAM")
            self.record["postgres_database_bytes"] = size
            self.record["postgres_settings"] = self.sql(
                "pg-settings",
                "SELECT name,setting,unit FROM pg_settings WHERE name IN ('shared_buffers','fsync','synchronous_commit','full_page_writes','checkpoint_timeout','max_wal_size','autovacuum','track_io_timing','jit') ORDER BY name",
            )
            for mode in ("tpcb-like", "select-only"):
                base = [
                    str(self.pg / "pgbench"),
                    "-h",
                    str(self.socket),
                    "-n",
                    "-b",
                    mode,
                    "-M",
                    "prepared",
                    "-c",
                    "4",
                    "-j",
                    "2",
                    "-P",
                    "10",
                    "--random-seed=42",
                ]
                self.sql(f"pg-{mode}-checkpoint", "CHECKPOINT")
                self.run(
                    f"pg-{mode}-warmup",
                    base + ["-T", str(self.args.warmup), "bench"],
                    timeout=self.args.warmup + 90,
                )
                self.record["results"]["postgres"][mode] = []
                for iteration in range(1, self.args.iterations + 1):
                    label = f"pg-{mode}-{iteration}"
                    before = self.sql(
                        label + "-stats-before",
                        "SELECT blks_read,blks_hit,blk_read_time,blk_write_time FROM pg_stat_database WHERE datname='bench'",
                    )
                    output = self.run(
                        label,
                        base
                        + [
                            "-T",
                            str(self.args.duration),
                            "-l",
                            "--sampling-rate=0.1",
                            f"--log-prefix={self.logs / label}",
                            "bench",
                        ],
                        timeout=self.args.duration + 120,
                        measured=True,
                    )
                    tps = float(re.search(r"^tps = ([\d.]+)", output, re.MULTILINE)[1])
                    latency = float(
                        re.search(r"^latency average = ([\d.]+)", output, re.MULTILINE)[
                            1
                        ]
                    )
                    transactions = int(
                        re.search(
                            r"number of transactions actually processed: (\d+)", output
                        )[1]
                    )
                    failures = re.search(
                        r"number of failed transactions: (\d+)", output
                    )
                    if failures and int(failures[1]):
                        raise RuntimeError("PostgreSQL transactions failed")
                    latencies = []
                    for path in self.logs.glob(label + ".*"):
                        if not path.name.rsplit(".", 1)[1].isdigit():
                            continue
                        for line in path.read_text().splitlines():
                            fields = line.split()
                            latencies.append(float(fields[2]) / 1000)
                    latencies.sort()
                    if not latencies:
                        raise RuntimeError("Missing pgbench latency samples")
                    after = self.sql(
                        label + "-stats-after",
                        "SELECT blks_read,blks_hit,blk_read_time,blk_write_time FROM pg_stat_database WHERE datname='bench'",
                    )
                    self.record["results"]["postgres"][mode].append(
                        {
                            "iteration": iteration,
                            "transactions_per_second": tps,
                            "latency_mean_ms": latency,
                            "latency_p95_sampled_ms": latencies[
                                math.ceil(len(latencies) * 0.95) - 1
                            ],
                            "latency_p99_sampled_ms": latencies[
                                math.ceil(len(latencies) * 0.99) - 1
                            ],
                            "latency_sample_count": len(latencies),
                            "transactions": transactions,
                            "stats_before": before,
                            "stats_after": after,
                        }
                    )
                    self.persist()
        finally:
            if started:
                self.run(
                    "pg-stop",
                    [
                        str(self.pg / "pg_ctl"),
                        "-D",
                        str(self.pgdata),
                        "-m",
                        "fast",
                        "-w",
                        "-t",
                        "60",
                        "stop",
                    ],
                )
        shutil.rmtree(self.pgdata)

    def rocksdb(self) -> None:
        database = self.root / "rocksdb"
        base = [
            str(self.tools / "usr/bin/db_bench"),
            f"--db={database}",
            f"--num={self.args.rocks_keys}",
            "--key_size=16",
            "--value_size=1024",
            "--compression_type=none",
            "--cache_size=268435456",
            "--write_buffer_size=67108864",
            "--max_background_jobs=2",
            "--bloom_bits=10",
            "--seed=42",
            "--statistics=1",
            "--histogram=1",
            "--stats_interval_seconds=10",
            "--ops_between_duration_checks=100",
            "--max_bytes_for_level_base=268435456",
        ]
        self.run(
            "rocks-load",
            base
            + [
                "--benchmarks=fillseq,flush,waitforcompaction",
                "--threads=1",
                "--batch_size=1000",
                "--disable_wal=1",
            ],
            timeout=1200,
        )
        self.record["rocksdb_database_bytes"] = sum(
            p.stat().st_size for p in database.glob("*.sst")
        )
        if (
            self.record["rocksdb_database_bytes"]
            <= int(Path("/proc/meminfo").read_text().splitlines()[0].split()[1]) * 1024
        ):
            raise RuntimeError("RocksDB SST files must exceed guest RAM")
        modes = [
            ("readrandom", ["--threads=2", "--sync=0"]),
            ("overwrite", ["--threads=1", "--sync=1"]),
            (
                "readrandomwriterandom",
                ["--threads=2", "--sync=1", "--readwritepercent=90"],
            ),
        ]
        for mode, flags in modes:
            command = (
                base
                + [f"--benchmarks={mode}", "--use_existing_db=1", "--disable_wal=0"]
                + flags
            )
            self.run(
                f"rocks-{mode}-warmup",
                command + [f"--duration={self.args.warmup}"],
                timeout=self.args.warmup + 120,
            )
            self.record["results"]["rocksdb"][mode] = []
            for iteration in range(1, self.args.iterations + 1):
                label = f"rocks-{mode}-{iteration}"
                output = self.run(
                    label,
                    command + [f"--duration={self.args.duration}"],
                    timeout=self.args.duration + 180,
                    measured=True,
                )
                match = re.search(
                    r"^" + mode + r"\s*:\s*([\d.]+) micros/op\s*([\d.]+) ops/sec",
                    output,
                    re.MULTILINE,
                )
                if not match:
                    raise RuntimeError(f"Missing RocksDB summary for {mode}")
                percentiles = {}
                for operation, body in re.findall(
                    r"Microseconds per (\w+):\n(.*?)(?=Microseconds per |rocksdb\.|\Z)",
                    output,
                    re.DOTALL,
                ):
                    percentile = re.search(r"Percentiles:.*?\bP99: ([\d.]+)", body)
                    if percentile:
                        percentiles[operation] = float(percentile[1])
                self.record["results"]["rocksdb"][mode].append(
                    {
                        "iteration": iteration,
                        "operations_per_second": float(match[2]),
                        "micros_per_operation_reported": float(match[1]),
                        "latency_p99_by_operation_us": percentiles,
                        "database_sst_bytes": sum(
                            p.stat().st_size for p in database.glob("*.sst")
                        ),
                        "free_disk_bytes": shutil.disk_usage(self.root).free,
                    }
                )
                self.persist()
                self.run(
                    label + "-settle",
                    base
                    + ["--benchmarks=flush,waitforcompaction", "--use_existing_db=1"],
                    timeout=600,
                )
        shutil.rmtree(database)

    def execute(self) -> None:
        try:
            self.setup()
            self.postgres()
            self.rocksdb()
            self.record["status"] = "complete"
        except Exception:
            self.record["status"] = "failed"
            self.record["error"] = traceback.format_exc()
            raise
        finally:
            self.record["finished_at"] = now()
            self.persist()
            with tarfile.open(self.root / "artifacts.tar.gz", "w:gz") as archive:
                archive.add(self.logs, arcname="logs")
                archive.add(self.root / "run.json", arcname="run.json")
            (self.root / "done").write_text(self.record["status"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools", required=True)
    parser.add_argument("--tools-sha256", required=True)
    parser.add_argument("--duration", type=int, default=60)
    parser.add_argument("--warmup", type=int, default=15)
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--pg-scale", type=int, default=400)
    parser.add_argument("--rocks-keys", type=int, default=6_000_000)
    args = parser.parse_args()
    if os.geteuid() == 0:
        subprocess.run(["useradd", "-m", "-s", "/bin/sh", "dbbench"], check=True)
        user = pwd.getpwnam("dbbench")
        os.setgroups([])
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
        os.environ["HOME"] = user.pw_dir
        os.environ["USER"] = user.pw_name
    Campaign(args).execute()


if __name__ == "__main__":
    main()
