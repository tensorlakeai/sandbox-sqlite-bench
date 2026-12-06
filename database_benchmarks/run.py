#!/usr/bin/env python3
"""Run the database campaign on one disposable VM; providers may run in parallel."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run_vm_benchmarks import Provider, bounded, cli, log, save

ROOT = Path(__file__).resolve().parents[1]


def setup_command(provider: Provider, argv: list[str]) -> tuple[str, str]:
    """Retry idempotent setup/status operations while the sandbox becomes ready."""
    for attempt in range(8):
        try:
            return provider.execute(argv)
        except RuntimeError as error:
            if (
                provider.name != "tensorlake"
                or "SANDBOX_NOT_READY" not in str(error)
                or attempt == 7
            ):
                raise
            log(f"tensorlake: retrying idempotent guest operation ({attempt + 1}/8)")
            time.sleep(2)
    raise AssertionError("Unreachable retry exit")


def upload(provider: Provider, local: Path, remote: str) -> None:
    if provider.name == "tensorlake":
        if local.stat().st_size <= 4 * 1024 * 1024:
            for attempt in range(8):
                try:
                    provider.tl("cp", str(local), f"{provider.id}:{remote}")
                    break
                except RuntimeError as error:
                    if "SANDBOX_NOT_READY" not in str(error) or attempt == 7:
                        raise
                    log(
                        f"tensorlake: retrying upload of {local.name} ({attempt + 1}/8)"
                    )
                    time.sleep(2)
            return
        # Bound individual transfer sizes.
        parts_directory = remote + ".parts"
        setup_command(provider, ["mkdir", "-p", parts_directory])
        with tempfile.TemporaryDirectory(prefix="dbbench-upload-") as temporary:
            parts = []
            with local.open("rb") as source:
                while block := source.read(4 * 1024 * 1024):
                    part = Path(temporary) / f"{len(parts):04d}"
                    part.write_bytes(block)
                    parts.append(part)

            def transfer(part: Path) -> None:
                log(
                    f"tensorlake: uploading tool chunk {int(part.name) + 1}/{len(parts)}"
                )
                command = [
                    "tl",
                    "--context",
                    provider.args.tensorlake_context,
                    "sbx",
                    "cp",
                    str(part),
                    f"{provider.id}:{parts_directory}/{part.name}",
                ]
                for attempt in range(8):
                    try:
                        cli(command, timeout=90)
                        break
                    except RuntimeError as error:
                        if "SANDBOX_NOT_READY" not in str(error) or attempt == 7:
                            raise
                        log(
                            f"tensorlake: retrying tool chunk {part.name} ({attempt + 1}/8)"
                        )
                        time.sleep(2)

            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(transfer, parts))
        join = (
            "import pathlib,shutil,fcntl\n"
            f"p=pathlib.Path({parts_directory!r})\n"
            f"with open({(remote + '.lock')!r}, 'w') as lock:\n"
            " fcntl.flock(lock,fcntl.LOCK_EX)\n"
            " if p.exists():\n"
            f"  with open({remote!r}, 'wb') as f:\n"
            "   for x in sorted(p.iterdir()):\n"
            "    with x.open('rb') as source: shutil.copyfileobj(source,f)\n"
            "  shutil.rmtree(p)\n"
        )
        setup_command(provider, ["python3", "-c", join])
    elif provider.name == "modal":
        provider.sandbox.filesystem.write_bytes(local.read_bytes(), remote)
    elif provider.name == "e2b":
        provider.sandbox.files.write(remote, local.read_bytes())
    else:
        provider.sandbox.fs.upload_file(local, remote)


def download(provider: Provider, remote: str, local: Path) -> None:
    if provider.name == "tensorlake":
        provider.tl("cp", f"{provider.id}:{remote}", str(local))
    elif provider.name == "modal":
        local.write_bytes(provider.sandbox.filesystem.read_bytes(remote))
    elif provider.name == "e2b":
        local.write_bytes(provider.sandbox.files.read(remote, format="bytes"))
    else:
        provider.sandbox.fs.download_file(remote, local)


def run(args: argparse.Namespace) -> None:
    output = args.output / args.provider
    output.mkdir(parents=True, exist_ok=False)
    provider = Provider(args, args.provider)
    tools_sha = hashlib.sha256(args.tools.read_bytes()).hexdigest()
    guest_path = args.guest
    (output / "guest.py").write_bytes(guest_path.read_bytes())
    (output / "runner.py").write_bytes(Path(__file__).read_bytes())
    record: dict[str, Any] = {
        "provider": args.provider,
        "started_at": datetime.now(UTC).isoformat(),
        "source_commit": cli(["git", "-C", str(ROOT), "rev-parse", "HEAD"]),
        "guest_sha256": hashlib.sha256(guest_path.read_bytes()).hexdigest(),
        "tools_sha256": tools_sha,
        "client_versions": {
            p: importlib.metadata.version(p) for p in ("modal", "e2b", "daytona")
        },
    }
    try:
        log(f"{args.provider}: creating 2-vCPU / 4-GiB VM")
        with bounded(f"{args.provider} create", 600):
            provider.create(f"databases-{int(time.time())}-{args.provider}")
        record.update(sandbox_id=provider.id, details=provider.details)
        save(output / "provider.json", record)
        with bounded(f"{args.provider} deploy", 600):
            probe_command = [
                "python3",
                "-c",
                "import json,os,pathlib,shutil; h=pathlib.Path.home(); print(json.dumps(dict(uid=os.geteuid(),home=str(h),free_bytes=shutil.disk_usage(h).free)))",
            ]
            for attempt in range(12):
                try:
                    probe, _ = provider.execute(probe_command)
                    break
                except RuntimeError as error:
                    if "SANDBOX_NOT_READY" not in str(error) or attempt == 11:
                        raise
                    log(
                        f"{args.provider}: waiting for sandbox readiness ({attempt + 1}/12)"
                    )
                    time.sleep(5)
            record["preflight"] = json.loads(probe)
            if record["preflight"]["free_bytes"] < 9_200_000_000:
                raise RuntimeError(
                    "Insufficient free disk space for the common dataset"
                )
            home = (
                "/home/dbbench"
                if record["preflight"]["uid"] == 0
                else record["preflight"]["home"]
            )
            remote_root = home + "/database-bench"
            record["remote_root"] = remote_root
            upload(provider, args.tools, "/tmp/database-tools.tar.gz")
            upload(provider, guest_path, "/tmp/database-guest.py")
            setup_command(
                provider,
                [
                    "chmod",
                    "644",
                    "/tmp/database-tools.tar.gz",
                    "/tmp/database-guest.py",
                ],
            )
            argv = [
                "python3",
                "-u",
                "/tmp/database-guest.py",
                "--tools",
                "/tmp/database-tools.tar.gz",
                "--tools-sha256",
                tools_sha,
                "--duration",
                str(args.duration),
                "--iterations",
                str(args.iterations),
                "--warmup",
                str(args.warmup),
                "--pg-scale",
                str(args.pg_scale),
                "--rocks-keys",
                str(args.rocks_keys),
            ]
            start = (
                "import subprocess,pathlib,fcntl\n"
                "with open('/tmp/database-launch.lock','w') as lock:\n"
                " fcntl.flock(lock,fcntl.LOCK_EX)\n"
                " pidfile=pathlib.Path('/tmp/database-worker.pid')\n"
                " if not pidfile.exists():\n"
                "  f=open('/tmp/database-worker.log','w')\n"
                f"  p=subprocess.Popen({argv!r},stdout=f,stderr=subprocess.STDOUT,start_new_session=True)\n"
                "  pidfile.write_text(str(p.pid))\n"
                " print(pidfile.read_text())\n"
            )
            if provider.name == "tensorlake":
                # Keep the benchmark as the API-owned process. A background
                # child of a completed exec can be reclaimed with its parent.
                # --detach cannot take --timeout; bound it in the guest and
                # retain the outer campaign deadline and VM lifetime as well.
                detached_start = (
                    "import os,pathlib\n"
                    "pathlib.Path('/tmp/database-worker.pid').write_text(str(os.getpid()))\n"
                    "with open('/tmp/database-worker.log','w') as output:\n"
                    " os.dup2(output.fileno(),1)\n"
                    " os.dup2(output.fileno(),2)\n"
                    f"os.execvp({argv[0]!r},{argv!r})\n"
                )
                pid = provider.tl(
                    "exec",
                    "--detach",
                    provider.id,
                    "--",
                    "timeout",
                    "--signal=TERM",
                    "--kill-after=10s",
                    str(args.vm_timeout - 300),
                    "python3",
                    "-c",
                    detached_start,
                )
            else:
                pid, _ = setup_command(provider, ["python3", "-c", start])
            record["guest_pid"] = int(pid.strip())
            save(output / "provider.json", record)
        started = time.monotonic()
        prior = ""
        while time.monotonic() - started < args.vm_timeout - 300:
            status_script = (
                "import pathlib,json,os; r=pathlib.Path("
                + repr(remote_root)
                + '); p=r/"run.json"; '
                "d=json.loads(p.read_text()) if p.exists() else {}; "
                'print(json.dumps(dict(status=d.get("status"),phase=d.get("phase"),done=(r/"done").exists(),'
                'log=pathlib.Path("/tmp/database-worker.log").read_text()[-1500:])))'
            )
            with bounded(f"{args.provider} status", 180):
                stdout, _ = setup_command(provider, ["python3", "-c", status_script])
            status = json.loads(stdout)
            phase = status["phase"] or "starting"
            log(f"{args.provider}: {phase}, {time.monotonic() - started:.0f}s elapsed")
            (output / "latest.log").write_text(status["log"])
            if phase != prior:
                save(output / "status.json", status)
                prior = phase
            if status["done"]:
                with bounded(f"{args.provider} collect", 300):
                    download(
                        provider,
                        remote_root + "/run.json",
                        output / "run.json",
                    )
                    download(
                        provider,
                        remote_root + "/artifacts.tar.gz",
                        output / "artifacts.tar.gz",
                    )
                    stdout, _ = setup_command(
                        provider, ["cat", "/tmp/database-worker.log"]
                    )
                    (output / "guest.log").write_text(stdout)
                if status["status"] != "complete":
                    raise RuntimeError(
                        json.loads((output / "run.json").read_text()).get(
                            "error", status["log"]
                        )
                    )
                record["status"] = "complete"
                break
            if status["status"] == "failed":
                log(f"{args.provider}: guest failed, waiting for artifact collection")
            time.sleep(20)
        else:
            raise TimeoutError("Campaign exceeded the VM execution deadline")
    except Exception as error:
        record["error"] = str(error)
        record["status"] = "failed"
        raise
    finally:
        record["details"] = provider.details
        if provider.id:
            record["sandbox_id"] = provider.id
            log(f"{args.provider}: cleaning up {provider.id}")
            try:
                with bounded(f"{args.provider} cleanup", 180):
                    record["cleanup"] = provider.destroy()
            except Exception as error:  # noqa: BLE001 — preserve cleanup evidence and fail below.
                record["cleanup_error"] = str(error)
                log(f"{args.provider}: cleanup failed: {error}")
        record["finished_at"] = datetime.now(UTC).isoformat()
        save(output / "provider.json", record)
    if "cleanup_error" in record:
        raise RuntimeError(record["cleanup_error"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=("tensorlake", "modal", "e2b", "daytona"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--tools", required=True, type=Path)
    parser.add_argument(
        "--guest", type=Path, default=Path(__file__).with_name("guest.py")
    )
    parser.add_argument("--duration", type=int, default=60)
    parser.add_argument("--warmup", type=int, default=15)
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--pg-scale", type=int, default=400)
    parser.add_argument("--rocks-keys", type=int, default=6_000_000)
    parser.add_argument("--vm-timeout", type=int, default=3600)
    parser.add_argument("--disk-mib", type=int, default=32768)
    parser.add_argument("--tensorlake-context", default="default")
    parser.add_argument("--tensorlake-sandbox-id")
    parser.add_argument("--modal-app", default="database-vm-benchmark")
    parser.add_argument("--modal-region", default="us-east")
    parser.add_argument("--e2b-template", default="bench-2cpu-4gb")
    parser.add_argument(
        "--e2b-config", type=Path, default=Path.home() / ".e2b/config.json"
    )
    credentials = parser.add_mutually_exclusive_group(required=False)
    credentials.add_argument("--daytona-api-key-file", type=Path)
    credentials.add_argument("--daytona-credentials-file", type=Path)
    parser.add_argument("--daytona-region", default="us-east-ash-1")
    args = parser.parse_args()
    if (
        min(args.duration, args.iterations, args.warmup, args.pg_scale, args.rocks_keys)
        <= 0
    ):
        parser.error("Workload parameters must be positive")
    run(args)


if __name__ == "__main__":
    main()
