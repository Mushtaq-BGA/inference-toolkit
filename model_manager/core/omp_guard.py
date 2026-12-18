"""vLLM-on-CPU guard, started by the main container's postStart hook (stdlib only; runs in the model image).
vLLM pins OpenMP threads once at start; if the cpuset moves later the guard stops it so kubelet restarts and re-binds."""
from __future__ import annotations

import os
import re
import signal
import sys
import time

CPUSET = "/sys/fs/cgroup/cpuset.cpus.effective"
PERIOD = 30   # seconds between checks
STRIKES = 3   # consecutive bad checks before a restart: rides out a cpuset that is still settling
GRACE = 60    # seconds the server gets to stop on SIGTERM


def cpus(spec: str) -> set[int]:
    """CPU ids in a list such as '0-3,8', '{0,1,2}' or '0 1 2'; ValueError on anything else."""
    out: set[int] = set()
    for part in re.split(r"[\s,]+", spec.strip("{}[] \n")):
        if part:
            lo, _, hi = part.partition("-")
            out.update(range(int(lo), int(hi or lo) + 1))
    return out


def binding(env: dict[str, str]) -> set[int] | None:
    """The CPUs vLLM bound this process's OpenMP threads to (as it sets them for libiomp, libgomp or other), or None."""
    m = re.search(r"proclist=\[([^\]]*)\]", env.get("KMP_AFFINITY", ""))
    spec = m.group(1) if m else env.get("GOMP_CPU_AFFINITY") or (env.get("OMP_PLACES") if env.get("OMP_PROC_BIND") else "")
    try:
        return cpus(spec) if spec else None
    except ValueError:  # symbolic places (cores, sockets) or strides: nothing to compare
        return None


def environ(path: str) -> dict[str, str] | None:
    try:
        with open(path, "rb") as f:
            raw = f.read().decode(errors="replace")
    except OSError:  # the process is gone
        return None
    return dict(v.partition("=")[::2] for v in raw.split("\0") if "=" in v)


def allowed_cpus(cpuset: str = CPUSET) -> set[int]:
    try:
        with open(cpuset, encoding="ascii") as f:
            return cpus(f.read())
    except (OSError, ValueError):  # cgroup v1: a fresh process gets the cpuset as its affinity
        return os.sched_getaffinity(0)


def mismatch(proc: str = "/proc", cpuset: str = CPUSET) -> str:
    """Why some OpenMP worker no longer fits the container's cpuset, or '' when all fit (or none is bound yet)."""
    allowed = allowed_cpus(cpuset)
    for pid in sorted(filter(str.isdigit, os.listdir(proc)), key=int):
        env = environ(f"{proc}/{pid}/environ") if int(pid) != os.getpid() else None
        bound = binding(env) if env else None
        if bound is None:
            continue
        threads = env.get("OMP_NUM_THREADS", "")
        if not bound <= allowed or (threads.isdigit() and int(threads) > len(allowed)):
            return (f"pid {pid}: OpenMP bound to {len(bound)} CPUs {min(bound)}-{max(bound)} "
                    f"(OMP_NUM_THREADS={threads or '-'}), cpuset has {len(allowed)} CPUs {min(allowed)}-{max(allowed)}")
    return ""


def stop() -> None:
    """SIGTERM the server (PID 1); if it is still up after GRACE, SIGKILL the rest so it exits on its dead engine."""
    os.kill(1, signal.SIGTERM)
    deadline = time.monotonic() + GRACE
    while time.monotonic() < deadline:
        time.sleep(2)
        if not os.path.exists("/proc/1"):
            return
    for pid in filter(str.isdigit, os.listdir("/proc")):
        if int(pid) not in (1, os.getpid()):
            try:
                os.kill(int(pid), signal.SIGKILL)
            except OSError:
                pass


def log(msg: str) -> None:
    print(f"[omp-guard] {msg}", flush=True)


def watch() -> None:
    strikes = 0
    while True:
        time.sleep(PERIOD)
        why = mismatch()
        strikes = strikes + 1 if why else 0
        if strikes >= STRIKES:
            log(f"{why}; stopping the server so it restarts and re-binds")
            stop()
            return


def daemonize() -> bool:
    """Fork a detached child (True in it); the hook's own process returns at once so the container can start."""
    if os.fork():
        return False
    os.setsid()
    try:  # the container's log, so the restart reason shows in `kubectl logs --previous`
        out = os.open("/proc/1/fd/2", os.O_WRONLY | os.O_APPEND)
    except OSError:
        out = os.open(os.devnull, os.O_WRONLY)
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.dup2(out, 1)
    os.dup2(out, 2)
    return True


def main(argv: list[str]) -> int:
    if argv[:1] == ["--check"]:  # one-shot: python3 omp_guard.py --check [proc-dir [cpuset-file]]
        why = mismatch(*argv[1:3])
        print(why or "ok")
        return 1 if why else 0
    if daemonize():
        watch()
        os._exit(0)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
