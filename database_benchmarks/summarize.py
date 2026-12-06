#!/usr/bin/env python3
"""Validate recorded measurements and summarize accepted provider runs."""

from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import math
import re
import shutil
import statistics
import tarfile
from pathlib import Path
from typing import Any

LABELS = {
    "tensorlake": "Tensorlake",
    "modal": "Modal VM",
    "e2b": "E2B",
    "daytona": "Daytona VM",
}
MODES = {
    "postgres": ("tpcb-like", "select-only"),
    "rocksdb": ("readrandom", "overwrite", "readrandomwriterandom"),
}


def summarize(values: list[float]) -> dict[str, float]:
    return {"mean": statistics.mean(values), "stddev": statistics.stdev(values)}


def histogram_p99(output: str) -> dict[str, float]:
    values = {}
    for operation, body in re.findall(
        r"Microseconds per (\w+):\n(.*?)(?=Microseconds per |rocksdb\.|\Z)",
        output,
        re.DOTALL,
    ):
        percentile = re.search(r"Percentiles:.*?\bP99: ([\d.]+)", body)
        if percentile:
            values[operation] = float(percentile[1])
    return values


def public_record(record: dict[str, Any], provider: str) -> dict[str, Any]:
    """Keep benchmark evidence without publishing platform implementation metadata."""
    result = copy.deepcopy(record)
    if provider == "tensorlake":
        machine = result["machine"]
        machine.pop("uname", None)
        machine.pop("user", None)
        for mount in machine["mount"]["filesystems"]:
            mount.pop("source", None)
            mount.pop("options", None)
        if "provenance" in result:
            result["provenance"]["runtime"] = "Tensorlake VM"
    return result


def publish_archive(source: Path, target: Path, provider: str) -> None:
    """Apply the same metadata policy to embedded records; preserve every log byte."""
    if provider != "tensorlake":
        shutil.copyfile(source, target)
        return
    with tarfile.open(source) as original, tarfile.open(target, "w:gz") as published:
        for member in original.getmembers():
            if not member.isfile():
                published.addfile(member)
                continue
            with original.extractfile(member) as content:
                if member.name == "run.json":
                    data = json.dumps(
                        public_record(json.load(content), provider), indent=2
                    ).encode() + b"\n"
                    member.size = len(data)
                    published.addfile(member, io.BytesIO(data))
                else:
                    published.addfile(member, content)


def validate(directory: Path) -> tuple[str, dict[str, Any], dict[str, Any]]:
    provider = json.loads((directory / "provider.json").read_text())
    record = json.loads((directory / "run.json").read_text())
    name = provider["provider"]
    assert name in LABELS
    assert record["status"] == provider["status"] == "complete"
    assert provider.get("cleanup") and not provider.get("cleanup_error")
    assert record["config"]["tools_sha256"] == provider["tools_sha256"]
    assert (
        hashlib.sha256((directory / "guest.py").read_bytes()).hexdigest()
        == provider["guest_sha256"]
    )
    assert record["machine"]["effective_cpus"] == 2
    memory = int(record["machine"]["meminfo"].splitlines()[0].split()[1]) * 1024
    assert record["postgres_database_bytes"] > memory
    assert record["rocksdb_database_bytes"] > memory
    measurements = {c["label"]: c for c in record["commands"] if "before" in c}
    assert all(c["exit_code"] == 0 for c in record["commands"])
    assert len(measurements) == record["config"]["iterations"] * 5
    result: dict[str, Any] = {}
    with tarfile.open(directory / "artifacts.tar.gz") as archive:
        for engine, modes in MODES.items():
            result[engine] = {}
            for mode in modes:
                rows = record["results"][engine][mode]
                assert len(rows) == record["config"]["iterations"]
                for index, row in enumerate(rows, 1):
                    assert row["iteration"] == index
                    label = (
                        ("pg-" if engine == "postgres" else "rocks-")
                        + mode
                        + f"-{index}"
                    )
                    command = measurements[label]
                    assert (
                        record["config"]["duration"]
                        <= command["elapsed_seconds"]
                        < record["config"]["duration"] + 15
                    )
                    stdout = (
                        archive.extractfile("logs/" + label + ".stdout").read().decode()
                    )
                    stderr = (
                        archive.extractfile("logs/" + label + ".stderr").read().decode()
                    )
                    assert not re.search(
                        r"\b(?:get|put) error:|corruption|fatal:", stderr, re.IGNORECASE
                    )
                    if engine == "postgres":
                        assert not re.search(
                            r"number of failed transactions: [1-9]", stdout
                        )
                        assert (
                            float(
                                re.search(r"^tps = ([\d.]+)", stdout, re.MULTILINE)[1]
                            )
                            == row["transactions_per_second"]
                        )
                        latencies = []
                        for member in archive.getmembers():
                            if re.fullmatch(
                                re.escape("logs/" + label) + r"\.\d+(?:\.\d+)?",
                                member.name,
                            ):
                                for line in archive.extractfile(member):
                                    latencies.append(float(line.split()[2]) / 1000)
                        latencies.sort()
                        assert len(latencies) == row["latency_sample_count"]
                        assert (
                            latencies[math.ceil(len(latencies) * 0.95) - 1]
                            == row["latency_p95_sampled_ms"]
                        )
                        assert (
                            latencies[math.ceil(len(latencies) * 0.99) - 1]
                            == row["latency_p99_sampled_ms"]
                        )
                    else:
                        match = re.search(
                            r"^"
                            + mode
                            + r"\s*:\s*([\d.]+) micros/op\s*([\d.]+) ops/sec",
                            stdout,
                            re.MULTILINE,
                        )
                        assert float(match[2]) == row["operations_per_second"]
                        # db_bench emits separate read/write histograms in mixed mode.
                        # Preserve both, rather than calling its first histogram overall latency.
                        row["latency_p99_by_operation_us"] = histogram_p99(stdout)
                        row.pop("latency_p99_us", None)
                        required = (
                            {"read"}
                            if mode == "readrandom"
                            else {"write"}
                            if mode == "overwrite"
                            else {"read", "write"}
                        )
                        assert set(row["latency_p99_by_operation_us"]) == required
                throughput = (
                    "transactions_per_second"
                    if engine == "postgres"
                    else "operations_per_second"
                )
                summary = {
                    "throughput": summarize([r[throughput] for r in rows]),
                    "iterations": rows,
                }
                if engine == "postgres":
                    summary["latency_p95_sampled_ms_mean"] = statistics.mean(
                        r["latency_p95_sampled_ms"] for r in rows
                    )
                else:
                    summary["latency_p99_us_mean_by_operation"] = {
                        op: statistics.mean(
                            r["latency_p99_by_operation_us"][op] for r in rows
                        )
                        for op in rows[0]["latency_p99_by_operation_us"]
                    }
                result[engine][mode] = summary
    record["provenance"] = {
        k: provider[k]
        for k in ("guest_sha256", "tools_sha256", "source_commit", "client_versions")
    }
    record["provenance"]["cleanup_confirmed"] = True
    record["provenance"]["runtime"] = {
        "tensorlake": "Tensorlake VM",
        "modal": "Modal VM (runtime=vm)",
        "e2b": "Firecracker VM",
        "daytona": "Daytona v2 Linux VM",
    }[name]
    return name, record, result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dirs", type=Path, nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    records, summaries = {}, {}
    for directory in args.run_dirs:
        name, record, result = validate(directory)
        assert name not in records
        records[name], summaries[name] = record, result
        print(
            f"{LABELS[name]}: verified 15 measurements, raw output, latency samples, and cleanup"
        )
    assert len({r["provenance"]["tools_sha256"] for r in records.values()}) == 1
    assert len({r["provenance"]["guest_sha256"] for r in records.values()}) == 1
    for field in ("iterations", "duration", "warmup", "pg_scale", "rocks_keys"):
        assert len({r["config"][field] for r in records.values()}) == 1
    args.output.mkdir(parents=True, exist_ok=False)
    for directory in args.run_dirs:
        name = json.loads((directory / "provider.json").read_text())["provider"]
        target = args.output / name
        target.mkdir()
        publish_archive(directory / "artifacts.tar.gz", target / "artifacts.tar.gz", name)
        (target / "run.json").write_text(
            json.dumps(public_record(records[name], name), indent=2) + "\n"
        )
    shutil.copyfile(args.run_dirs[0] / "guest.py", args.output / "guest_at_run.py")
    data = {"providers": {p: LABELS[p] for p in records}, "results": summaries}
    (args.output / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    for engine, modes in MODES.items():
        for mode in modes:
            print(
                engine,
                mode,
                {
                    p: round(r[engine][mode]["throughput"]["mean"])
                    for p, r in summaries.items()
                },
            )


if __name__ == "__main__":
    main()
