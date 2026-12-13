#!/usr/bin/env python3
"""Rerun the unchanged SQLite workload in disposable cloud VMs.

Install modal==1.7.0, e2b==2.67.1, daytona==2.8.0 in a local venv.
Credentials stay in provider profiles or an explicitly supplied key file.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.metadata
import json
import os
import re
import shlex
import signal
import subprocess
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
MODES = ("default", "fsync", "large")
REMOTE = "/tmp/sqlite_benchmark.py"
PROBE = r"""
import hashlib,json,os,platform,pwd,sqlite3,subprocess,sys,tempfile
from pathlib import Path
def read(path):
    try: return Path(path).read_text().strip()
    except OSError: return None
def command(args):
    try: p=subprocess.run(args,capture_output=True,text=True,timeout=10)
    except FileNotFoundError: return None
    return p.stdout.strip() if p.returncode == 0 else None
def diskstats():
    result = {}
    for line in Path('/proc/diskstats').read_text().splitlines():
        fields = line.split()
        result[fields[2]] = dict(major=int(fields[0]), minor=int(fields[1]),
                                writes_completed=int(fields[7]), sectors_written=int(fields[9]))
    return result
home_directory = Path.home() / 'sqlite-bench'
home_directory.mkdir(exist_ok=True)
before = diskstats()
with tempfile.NamedTemporaryFile(dir=home_directory, prefix='storage-probe-') as probe:
    for _ in range(16):
        probe.write(os.urandom(1024 * 1024))
    probe.flush()
    os.fsync(probe.fileno())
    after = diskstats()
storage_deltas = {name: dict(
    major=values['major'], minor=values['minor'],
    writes_completed=values['writes_completed'] - before.get(name, {}).get('writes_completed', 0),
    sectors_written=values['sectors_written'] - before.get(name, {}).get('sectors_written', 0),
) for name, values in after.items()}
storage_deltas = {name: values for name, values in storage_deltas.items() if values['writes_completed']}
with tempfile.NamedTemporaryFile(dir='/var/tmp', prefix='sqlite-mount-probe-') as probe:
    probe.write(b'filesystem backing check\n')
    probe.flush()
    device = os.fstat(probe.fileno()).st_dev
    file_device = dict(major=os.major(device), minor=os.minor(device))
print(json.dumps(dict(
    uname=list(platform.uname()), python=sys.version, sqlite=sqlite3.sqlite_version,
    cpu_count=os.cpu_count(), affinity=sorted(os.sched_getaffinity(0)),
    cpuinfo=read('/proc/cpuinfo'), meminfo=read('/proc/meminfo'),
    cpu_max=read('/sys/fs/cgroup/cpu.max'), memory_max=read('/sys/fs/cgroup/memory.max'),
    tmp_mount=command(['findmnt','-J','-T','/tmp','-o','TARGET,SOURCE,FSTYPE,OPTIONS']),
    disk_mount=command(['findmnt','-J','-T','/var/tmp','-o','TARGET,SOURCE,FSTYPE,OPTIONS']),
    mountinfo=read('/proc/self/mountinfo'), pid1_mountinfo=read('/proc/1/mountinfo'),
    partitions=read('/proc/partitions'), var_tmp_file_device=file_device,
    guest_user=pwd.getpwuid(os.geteuid()).pw_name,
    home_database_path=str(home_directory / 'bench.db'),
    home_mount=command(['findmnt','-J','-T',str(home_directory),'-o','TARGET,SOURCE,FSTYPE,OPTIONS']),
    home_storage_probe=dict(bytes_written=16*1024*1024, fsync=True, block_device_deltas=storage_deltas),
    virtualization=command(['systemd-detect-virt']),
    benchmark_sha256=hashlib.sha256(Path('/tmp/sqlite_benchmark.py').read_bytes()).hexdigest(),
)))
"""


def save(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, default=str) + "\n")


def log(message: str) -> None:
    print(
        f"{datetime.now(UTC).isoformat(timespec='seconds')} {message}",
        flush=True,
    )


@contextlib.contextmanager
def bounded(label: str, seconds: int) -> Iterator[None]:
    def timed_out(signum: int, frame: Any) -> None:
        raise TimeoutError(f"{label} exceeded {seconds}s")

    stop = threading.Event()

    def heartbeat() -> None:
        while not stop.wait(20):
            log(f"Waiting: {label} (deadline {seconds}s)")

    previous = signal.signal(signal.SIGALRM, timed_out)
    signal.alarm(seconds)
    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
        stop.set()
        thread.join(timeout=1)


def cli(args: list[str], timeout: int = 120) -> str:
    result = subprocess.run(
        args, capture_output=True, text=True, timeout=timeout, check=False
    )
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stderr}")
    return result.stdout.strip()


def daytona_key(args: argparse.Namespace) -> str:
    if args.daytona_api_key_file is not None:
        return args.daytona_api_key_file.read_text().strip()
    if args.daytona_credentials_file is not None:
        for line in args.daytona_credentials_file.read_text().splitlines():
            entry = line.strip().removeprefix("export ").strip()
            name, separator, value = entry.partition("=")
            if separator and name.strip() == "DAYTONA_API_KEY":
                try:
                    values = shlex.split(value, comments=True)
                except ValueError:
                    # Accept a literal token with an accidentally unclosed opening
                    # quote; never interpret shell expressions or execute the file.
                    literal = value.strip()
                    if literal[:1] in ("'", '"') and re.fullmatch(
                        r"[A-Za-z0-9_.-]+", literal[1:]
                    ):
                        values = [literal[1:]]
                    else:
                        raise ValueError(
                            "Malformed DAYTONA_API_KEY assignment"
                        ) from None
                if len(values) == 1 and values[0]:
                    return values[0]
                raise ValueError("DAYTONA_API_KEY must contain one nonempty value")
        raise ValueError("Credentials file has no DAYTONA_API_KEY assignment")
    raise ValueError("Supply --daytona-api-key-file or --daytona-credentials-file")


class Provider:
    def __init__(self, args: argparse.Namespace, name: str) -> None:
        self.args, self.name = args, name
        self.sandbox: Any = None
        self.client: Any = None
        self.id = ""
        self.details: dict[str, Any] = {}

    def tl(self, *args: str) -> str:
        return cli(["tl", "--context", self.args.tensorlake_context, "sbx", *args], 650)

    def create(self, unique_name: str) -> None:
        vm_timeout = getattr(self.args, "vm_timeout", 1800)
        if self.name == "tensorlake":
            self.id = self.args.tensorlake_sandbox_id or self.tl(
                "create",
                "--cpus",
                "2",
                "--memory",
                "4096",
                "--timeout",
                str(vm_timeout),
                "--disk_mb",
                str(getattr(self.args, "disk_mib", 10240)),
                "--max-pending-secs",
                "120",
            )
            self.id = self.id.splitlines()[-1].strip()
            self.details = {"context": self.args.tensorlake_context}
            self.tl("wait", self.id, "--timeout", "180")
            self.details["description"] = self.tl("describe", self.id)
        elif self.name == "modal":
            import modal

            app = modal.App.lookup(self.args.modal_app, create_if_missing=True)
            image = modal.Image.from_registry("python:3.13-slim")
            self.sandbox = modal.Sandbox.create(
                "sleep",
                str(vm_timeout),
                app=app,
                image=image,
                runtime="vm",
                cpu=(2, 2),
                memory=(4096, 4096),
                timeout=vm_timeout,
                region=self.args.modal_region,
                name=unique_name,
            )
            self.id = self.sandbox.object_id
            self.details = {
                "runtime": "vm",
                "region": self.args.modal_region,
                "image": "python:3.13-slim",
                "app": self.args.modal_app,
            }
        elif self.name == "e2b":
            from e2b import Sandbox

            config = json.loads(self.args.e2b_config.read_text())
            self.sandbox = Sandbox.create(
                self.args.e2b_template,
                timeout=vm_timeout,
                api_key=config["teamApiKey"],
                metadata={"benchmark": unique_name},
                request_timeout=60,
            )
            self.id = self.sandbox.sandbox_id
            info = self.sandbox.get_info()
            self.details = {
                "template": info.template_id,
                "cpu_count": info.cpu_count,
                "memory_mb": info.memory_mb,
                "runtime": "Firecracker VM",
            }
            if (info.cpu_count, info.memory_mb) != (2, 4096):
                raise RuntimeError("E2B template must provide 2 CPUs and 4096 MiB")
        elif self.name == "bead":
            from e2b import Sandbox

            api_key = os.environ.get("BEAD_API_KEY")
            if not api_key:
                raise RuntimeError("BEAD_API_KEY is required for bead runs")
            domain = os.environ.get("BEAD_DOMAIN", "bead.run")
            control_url = os.environ.get("BEAD_CONTROL_URL", f"https://api.{domain}")
            self.sandbox = Sandbox.create(
                self.args.bead_template,
                timeout=vm_timeout,
                api_key=api_key,
                api_url=control_url,
                domain=domain,
                metadata={
                    "benchmark": unique_name,
                    "lane": "listings",
                    "task": "bench-sub-1",
                },
                request_timeout=60,
            )
            self.id = self.sandbox.sandbox_id
            info = self.sandbox.get_info()
            self.details = {
                "template": info.template_id,
                "cpu_count": info.cpu_count,
                "memory_mb": info.memory_mb,
                "runtime": "Firecracker VM",
            }
            if (info.cpu_count, info.memory_mb) != (2, 4096):
                raise RuntimeError("bead template must provide 2 CPUs and 4096 MiB")
        elif self.name == "daytona":
            from daytona import Daytona, DaytonaConfig
            from daytona.v2 import Resources

            self.client = Daytona(
                DaytonaConfig(
                    api_key=daytona_key(self.args),
                    request_timeout=60,
                )
            )
            log("daytona: registering python:3.13-slim VM image")
            image = self.client.v2.images.pull(
                "python:3.13-slim",
                name="sqlite-vm-benchmark-python313-20261203",
                region=self.args.daytona_region,
                cpu_arch="amd64",
                timeout=300,
            )
            if image.status != "ready":
                raise RuntimeError(f"Daytona image is not ready: {image.status}")
            self.details = {"image_id": image.id, "image_name": image.name}
            # Daytona v2 Linux sandboxes are VMs; v0 container creation is never used.
            self.sandbox = self.client.v2.create(
                image.id,
                name=unique_name,
                region=self.args.daytona_region,
                cpu_arch="amd64",
                resources=Resources(
                    cpu=1,
                    cpu_max=1,
                    memory=4,
                    memory_max=4,
                    disk=getattr(self.args, "disk_mib", 8192) / 1024,
                ),
                lifecycle_policy={
                    "timeout_seconds": vm_timeout,
                    "on_timeout": "delete",
                },
                wait_seconds=60,
                create_timeout_seconds=180,
            )
            self.id = self.sandbox.id
            self.sandbox.refresh_data()
            self.details.update(
                {
                    "api": "v2",
                    "runtime": "linux VM",
                    "region": self.args.daytona_region,
                    "image": "python:3.13-slim",
                    "sandbox_class": self.sandbox.sandbox_class,
                    "cpu_cores": self.sandbox.cpu,
                    "cpu_max_cores": self.sandbox.cpu_max,
                    "memory_gib": self.sandbox.memory,
                    "memory_max_gib": self.sandbox.memory_max,
                    "disk_gib": self.sandbox.disk,
                    "disk_max_gib": self.sandbox.disk_max,
                }
            )
            if self.sandbox.sandbox_class != "linux":
                raise RuntimeError("Daytona did not return a Linux VM")

    def upload(self) -> None:
        if self.name == "tensorlake":
            self.tl("cp", str(ROOT / "benchmark.py"), f"{self.id}:{REMOTE}")
        elif self.name == "modal":
            self.sandbox.filesystem.write_text(
                (ROOT / "benchmark.py").read_text(), REMOTE
            )
        elif self.name in ("e2b", "bead"):
            self.sandbox.files.write(REMOTE, (ROOT / "benchmark.py").read_bytes())
        else:
            self.sandbox.fs.upload_file(ROOT / "benchmark.py", REMOTE)

    def execute(self, argv: list[str]) -> tuple[str, str]:
        if self.name == "tensorlake":
            process = subprocess.run(
                [
                    "tl",
                    "--context",
                    self.args.tensorlake_context,
                    "sbx",
                    "exec",
                    "--timeout",
                    "600",
                    self.id,
                    "--",
                    *argv,
                ],
                capture_output=True,
                text=True,
                timeout=620,
                check=False,
            )
            if process.returncode:
                raise RuntimeError(
                    f"Guest exited {process.returncode}: {process.stderr}"
                )
            return process.stdout, process.stderr
        if self.name == "modal":
            process = self.sandbox.exec(*argv, timeout=600)
            stdout, stderr = process.stdout.read(), process.stderr.read()
            process.wait()
            code = process.returncode
        elif self.name in ("e2b", "bead"):
            process = self.sandbox.commands.run(
                shlex.join(argv), timeout=600, request_timeout=620
            )
            stdout, stderr, code = process.stdout, process.stderr, process.exit_code
        else:
            process = self.sandbox.exec(argv=argv, timeout=620, execution_timeout=600)
            stdout, stderr, code = process.stdout, process.stderr, process.exit_code
        if code:
            raise RuntimeError(f"Guest exited {code}: {stderr}")
        return stdout, stderr

    def destroy(self) -> str:
        if self.name == "tensorlake":
            self.tl("terminate", self.id)
            description = self.tl("describe", self.id)
            if "terminated" not in description.lower():
                raise RuntimeError("Tensorlake termination was not confirmed")
            return description
        if self.name == "modal":
            self.sandbox.terminate()
            self.sandbox.wait(raise_on_termination=False)
            status = self.sandbox.poll()
            if status is None:
                raise RuntimeError("Modal termination was not confirmed")
            return f"Terminated; exit status {status}"
        if self.name in ("e2b", "bead"):
            killed = self.sandbox.kill(request_timeout=60)
            if not killed:
                raise RuntimeError("E2B kill was not acknowledged")
            return "Kill acknowledged"
        self.client.v2.delete(self.sandbox, timeout=60)
        self.client.close()
        return "Deletion completed"


def run(args: argparse.Namespace, name: str) -> None:
    output = args.output / name
    output.mkdir(parents=True, exist_ok=False)
    (output / "runner.py").write_bytes(Path(__file__).read_bytes())
    provider = Provider(args, name)
    record: dict[str, Any] = {
        "provider": name,
        "started_at": datetime.now(UTC).isoformat(),
        "git_commit": cli(["git", "-C", str(ROOT), "rev-parse", "HEAD"]),
        "benchmark_sha256": hashlib.sha256(
            (ROOT / "benchmark.py").read_bytes()
        ).hexdigest(),
        "requested_cpus": 2,
        "requested_memory_mib": 4096,
        "iterations": args.iterations,
        "modes": args.modes,
        "suites": args.suites,
        "results": {},
        "client_versions": {
            p: importlib.metadata.version(p) for p in ("modal", "e2b", "daytona")
        },
    }
    try:
        log(f"{name}: creating VM")
        with bounded(f"{name} create", 600):
            provider.create(f"sqlite-{int(time.time())}-{name}")
        record.update(sandbox_id=provider.id, details=provider.details)
        save(output / "run.json", record)
        log(f"{name}: {provider.id}; verifying guest")
        with bounded(f"{name} probe", 180):
            provider.upload()
            stdout, stderr = provider.execute(["python3", "-c", PROBE])
            (output / "probe.stderr").write_text(stderr)
            probe = json.loads(stdout)
            save(output / "machine.json", probe)
            if probe["benchmark_sha256"] != record["benchmark_sha256"]:
                raise RuntimeError("Benchmark upload hash mismatch")
            quota = probe["cpu_max"]
            effective_cpus = len(probe["affinity"])
            if quota and quota.split()[0] != "max":
                amount, period = map(int, quota.split())
                effective_cpus = min(effective_cpus, amount / period)
            if effective_cpus != 2:
                raise RuntimeError(f"Expected 2 effective CPUs, found {effective_cpus}")
            memory_kib = int(probe["meminfo"].splitlines()[0].split()[1])
            if not 3500 <= memory_kib / 1024 <= 4200:
                raise RuntimeError(
                    f"Expected about 4 GiB guest memory, found {memory_kib} KiB"
                )
            if "home" in args.suites:
                if probe["home_mount"] is None:
                    raise RuntimeError("Cannot determine the guest home filesystem")
                filesystem = json.loads(probe["home_mount"])["filesystems"][0]["fstype"]
                if filesystem in ("tmpfs", "ramfs"):
                    raise RuntimeError("The guest home directory is memory-backed")
                deltas = probe["home_storage_probe"]["block_device_deltas"]
                if not any(
                    values["sectors_written"] >= 32768 for values in deltas.values()
                ):
                    raise RuntimeError(
                        "No guest block-device write evidence for the 16 MiB home-directory probe"
                    )
            record["database_paths"] = {
                "home": probe["home_database_path"],
                "published": "/tmp/bench.db",
                "disk": "/var/tmp/sqlite-bench.db",
            }
            save(output / "run.json", record)
        for suite in args.suites:
            record["results"][suite] = {}
            for mode in args.modes:
                label = f"{suite}-{mode}"
                log(f"{name}: running {label}, {args.iterations} iterations")
                argv = ["python3", "-u", REMOTE]
                if suite in ("disk", "home"):
                    # Load the exact source, changing only the database location.
                    wrapper = (
                        "import importlib.util; s=importlib.util.spec_from_file_location('bench',"
                        + repr(REMOTE)
                        + "); m=importlib.util.module_from_spec(s); "
                        "s.loader.exec_module(m); m.DB_PATH="
                        + repr(record["database_paths"][suite])
                        + "; m.main()"
                    )
                    argv = ["python3", "-u", "-c", wrapper]
                argv += ["--mode", mode, "--iterations", str(args.iterations)]
                with bounded(f"{name} {label}", 650):
                    stdout, stderr = provider.execute(argv)
                (output / f"{label}.stdout").write_text(stdout)
                (output / f"{label}.stderr").write_text(stderr)
                if stderr.strip():
                    raise RuntimeError(
                        f"Guest stderr is not empty; inspect {label}.stderr"
                    )
                result = json.loads(stdout.split("--- JSON ---", 1)[1])
                if (
                    result["row_count"]
                    != {"default": 60000, "fsync": 25000, "large": 250000}[mode]
                ):
                    raise RuntimeError("Unexpected row count")
                record["results"][suite][mode] = result
                save(output / "run.json", record)
                log(f"{name}: {label} total = {result['total_time']}")
    except Exception as error:
        record["error"] = str(error)
        raise
    finally:
        record["details"] = provider.details
        if provider.id:
            record["sandbox_id"] = provider.id
            record["details"] = provider.details
            log(f"{name}: cleaning up {provider.id}")
            try:
                with bounded(f"{name} cleanup", 150):
                    record["cleanup"] = provider.destroy()
            except Exception as error:  # noqa: BLE001 — persist cleanup failures, then fail the run below.
                record["cleanup_error"] = str(error)
                log(f"{name}: cleanup failed: {error}")
        record["finished_at"] = datetime.now(UTC).isoformat()
        save(output / "run.json", record)
    if "cleanup_error" in record:
        raise RuntimeError(record["cleanup_error"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=("tensorlake", "modal", "e2b", "bead", "daytona"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    parser.add_argument(
        "--suites", nargs="+", choices=("home", "published", "disk"), default=["home"]
    )
    parser.add_argument("--tensorlake-context", default="default")
    parser.add_argument(
        "--tensorlake-sandbox-id",
        help="Reuse a benchmark-owned VM; it will be terminated",
    )
    parser.add_argument("--modal-app", default="sqlite-vm-benchmark")
    parser.add_argument("--modal-region", default="us-east")
    parser.add_argument("--e2b-template", default="bench-2cpu-4gb")
    parser.add_argument("--bead-template", default="base")
    parser.add_argument(
        "--e2b-config", type=Path, default=Path.home() / ".e2b/config.json"
    )
    credentials = parser.add_mutually_exclusive_group()
    credentials.add_argument("--daytona-api-key-file", type=Path)
    credentials.add_argument(
        "--daytona-credentials-file",
        type=Path,
        help="Read only DAYTONA_API_KEY from shell assignments without executing the file",
    )
    parser.add_argument("--daytona-region", default="us-east-ash-1")
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("--iterations must be positive")
    run(args, args.provider)


if __name__ == "__main__":
    main()
