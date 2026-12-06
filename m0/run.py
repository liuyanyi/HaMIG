"""HaMIG single-GPU M0 compatibility runner (Linux, Python 3.9+)."""
import argparse
import contextlib
import hashlib
import json
import os
import platform
import select
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
MIB = 1024 ** 2
QUERY = "uuid,name,driver_version,memory.total,memory.free"


def capture(*cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return dict(code=p.returncode, stdout=p.stdout.strip(), stderr=p.stderr.strip())
    except (OSError, subprocess.TimeoutExpired) as e:
        return dict(code=None, error=str(e))


class Worker:
    def __init__(self, stack, args, label, cache=None, quota=None):
        env = dict(os.environ, CUDA_VISIBLE_DEVICES=args.gpu,
                   PYTORCH_NO_CUDA_MEMORY_CACHING="1")
        if cache:
            env.update(LD_PRELOAD=str(args.core), CUDA_REDIRECT=str(args.core),
                       CUDA_DEVICE_MEMORY_SHARED_CACHE=str(cache),
                       CUDA_DEVICE_MEMORY_LIMIT=f"{quota}m",
                       GPU_CORE_UTILIZATION_POLICY="disable")
        self.log = args.out / (label + ".stderr")
        err = stack.enter_context(self.log.open("w"))
        self.p = subprocess.Popen([sys.executable, str(HERE / "probe.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=err, env=env, text=True)
        stack.callback(self.close)
        self.trace = args.events
        self.label = label
        self.info = self.read("init")
        if self.info["uuid"].lower().removeprefix("gpu-") != args.gpu[4:].lower():
            raise RuntimeError("CUDA UUID mismatch")

    def read(self, operation):
        if not select.select([self.p.stdout], [], [], 120)[0]:
            raise RuntimeError(f"{self.label} timed out during {operation}")
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError(f"{self.label} exited; see {self.log.name}")
        data = json.loads(line)
        self.trace.append(dict(worker=self.label, operation=operation, observation=data))
        return data

    def allocate(self, size, expected):
        self.p.stdin.write(f"{size}\n")
        self.p.stdin.flush()
        data = self.read(f"allocate {size} MiB")
        if data["result"] != expected:
            raise RuntimeError(f"{self.label}: expected {expected}, observed {data['result']}")

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        finally:
            self.p.stdout.close()


def exercise(case, args, physical):
    q = args.quota_mib
    with contextlib.ExitStack() as stack:
        def sliced(label, group, quota):
            cache = args.out / f"{case}-{group}.cache"
            w = Worker(stack, args, f"{case}-{label}", cache, quota)
            if w.info["total"] != quota * MIB or not cache.is_file():
                raise RuntimeError(f"{label}: unexpected reported capacity or missing cache")
            return w

        a = sliced("A", "one", q)
        if case == "T03":
            a.allocate(q * 6 // 10, "allocated")
            b = sliced("B", "one", q)
            b.allocate(q // 16, "allocated")
            b.allocate(q // 2, "oom")
        else:
            b = sliced("B", "two", 2*q) if case == "T02" else None
            a.allocate(q // 4, "allocated")
            a.allocate(q, "oom")
            if b:
                b.allocate(q + q // 8, "allocated")
                b.allocate(q, "oom")
                native = Worker(stack, args, "T02-native")
                if native.info["total"] != physical:
                    raise RuntimeError("native CUDA capacity changed")
        sample = capture("nvidia-smi", "-i", args.gpu, "--query-gpu=" + QUERY,
                         "--format=csv,noheader,nounits")
        args.events.append(dict(case=case, physical_after=sample))
        if sample["code"] != 0 or int(sample["stdout"].rsplit(",", 1)[1]) < q:
            raise RuntimeError("insufficient evidence of physical headroom after allocation")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--gpu", help="full physical GPU UUID from nvidia-smi -L")
    p.add_argument("--core", type=Path, help="candidate libvgpu.so")
    p.add_argument("--core-commit")
    p.add_argument("--image", help="container image digest or host environment ID")
    p.add_argument("--quota-mib", type=int, default=1024)
    p.add_argument("--case", choices=["all", "T01", "T02", "T03"], default="all")
    p.add_argument("--collect-only", action="store_true")
    p.add_argument("--output-parent", type=Path, default=Path("m0-results"))
    args = p.parse_args()
    args.output_parent.mkdir(parents=True, exist_ok=True)
    args.out = Path(tempfile.mkdtemp(prefix="run-", dir=args.output_parent)).resolve()
    args.events = []
    env = dict(time=datetime.now(timezone.utc).isoformat(), kernel=platform.release(),
               python=sys.version, image=args.image, core_commit=args.core_commit,
               repository=capture("git", "-C", str(HERE), "rev-parse", "HEAD"),
               gpus=capture("nvidia-smi", "--query-gpu=" + QUERY, "--format=csv"),
               gpu=args.gpu, quota_mib=args.quota_mib, argv=sys.argv[1:])
    cases = ["T01", "T02", "T03"] if args.case == "all" else [args.case]
    results = {c: dict(status="NOT_RUN") for c in cases}
    try:
        if args.core:
            args.core = args.core.resolve()
            env.update(core=str(args.core), sha256=hashlib.sha256(args.core.read_bytes()).hexdigest())
        if args.collect_only:
            raise ValueError("environment collection only")
        if not args.gpu or not args.gpu.startswith("GPU-") or not args.core:
            raise ValueError("supply --gpu GPU-<uuid> and --core /path/to/libvgpu.so")
        if args.quota_mib < 512:
            raise ValueError("quota must be at least 512 MiB")
        if any(k in os.environ for k in ("LD_PRELOAD", "CUDA_REDIRECT",
               "CUDA_DEVICE_MEMORY_SHARED_CACHE", "CUDA_DEVICE_MEMORY_LIMIT")):
            raise ValueError("start in a clean native environment")
        if env["gpus"]["code"] != 0:
            raise ValueError("nvidia-smi unavailable; see environment")
        lock = Path("/tmp/vgpulock")
        lock.mkdir(exist_ok=True)
        if not os.access(lock, os.W_OK | os.X_OK):
            raise ValueError("lock directory is inaccessible")
        with contextlib.ExitStack() as stack:
            native = Worker(stack, args, "baseline")
            physical = native.info["total"]
            if native.info["free"] < (4 * args.quota_mib + 1024) * MIB:
                raise ValueError("need at least 4 × quota + 1024 MiB free")
            native.allocate(args.quota_mib + args.quota_mib // 8, "allocated")
        for case in cases:
            try:
                exercise(case, args, physical)
                results[case] = dict(status="PASS")
            except Exception as e:
                results[case] = dict(status="FAIL", reason=str(e))
    except Exception as e:
        for item in results.values():
            item["reason"] = str(e)
    report = dict(environment=env, results=results, events=args.events)
    (args.out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    lines = ["# HaMIG M0", "", *[f"- {c} **{r['status']}** {r.get('reason', '')}"
                                 for c, r in results.items()], "", "Detailed evidence: report.json"]
    (args.out / "report.md").write_text("\n".join(lines) + "\n")
    print(args.out, *lines[2:-2], sep="\n")
    if any(r["status"] == "FAIL" for r in results.values()):
        return 1
    return 0 if args.collect_only or all(r["status"] == "PASS" for r in results.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
