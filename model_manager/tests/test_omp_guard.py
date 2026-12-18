"""The vLLM-on-CPU OpenMP binding guard (core/omp_guard.py) and the postStart hook that starts it."""
from __future__ import annotations

import subprocess  # nosec B404
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import omp_guard, renderer  # noqa: E402
from core.config import Catalog, Model  # noqa: E402

MM = Path(__file__).resolve().parents[1]
IOMP = "KMP_AFFINITY=granularity=fine,explicit,proclist=[{}]"


def fake_proc(tmp_path: Path, cpuset: str, *environs: list[str]) -> tuple[str, str]:
    """A /proc with one process per environ list, and a cpuset.cpus.effective file."""
    proc = tmp_path / "proc"
    for pid, env in enumerate(environs, start=1):
        (proc / str(pid * 100)).mkdir(parents=True)
        (proc / str(pid * 100) / "environ").write_bytes("\0".join(env).encode() + b"\0")
    (proc / "self").mkdir(parents=True, exist_ok=True)  # non-numeric entries are skipped
    (tmp_path / "cpuset").write_text(cpuset + "\n")
    return str(proc), str(tmp_path / "cpuset")


@pytest.mark.parametrize("spec, cpus", [("0-3,8", {0, 1, 2, 3, 8}), ("{0,1,2}", {0, 1, 2}), ("4 5 6", {4, 5, 6}),
                                        ("192-194", {192, 193, 194}), ("7", {7})])
def test_cpus(spec, cpus):
    assert omp_guard.cpus(spec) == cpus


@pytest.mark.parametrize("env, bound", [
    ({"KMP_AFFINITY": "granularity=fine,explicit,proclist=[1,2,3]"}, {1, 2, 3}),
    ({"GOMP_CPU_AFFINITY": "4 5"}, {4, 5}),
    ({"OMP_PLACES": "{6,7}", "OMP_PROC_BIND": "true"}, {6, 7}),
    ({"OMP_PLACES": "cores", "OMP_PROC_BIND": "true"}, None),   # symbolic: nothing to compare
    ({"OMP_PLACES": "{6,7}"}, None),                            # not bound
    ({"OMP_NUM_THREADS": "8"}, None),                           # the API server, not a worker
])
def test_binding(env, bound):
    assert omp_guard.binding(env) == bound


def test_bound_inside_cpuset_passes(tmp_path):
    proc, cpuset = fake_proc(tmp_path, "184-191", ["PATH=/bin"], [IOMP.format("184,185,186"), "OMP_NUM_THREADS=3"])
    assert omp_guard.mismatch(proc, cpuset) == ""


def test_no_worker_yet_passes(tmp_path):
    proc, cpuset = fake_proc(tmp_path, "0-7", ["PATH=/bin", "OMP_NUM_THREADS=95"])
    assert omp_guard.mismatch(proc, cpuset) == ""


def test_bound_outside_cpuset_fails(tmp_path):
    # Today's qwen3guard: bound to 0-6 at start, NRI moved the container to 184-191.
    proc, cpuset = fake_proc(tmp_path, "184-191", [IOMP.format("0,1,2,3,4,5,6"), "OMP_NUM_THREADS=7"])
    assert omp_guard.mismatch(proc, cpuset) == (
        "pid 100: OpenMP bound to 7 CPUs 0-6 (OMP_NUM_THREADS=7), cpuset has 8 CPUs 184-191")


def test_more_threads_than_cpus_fails(tmp_path):
    # Today's 30b: started on all 384 CPUs while NRI was down, then shrunk to 56.
    proc, cpuset = fake_proc(tmp_path, "136-191", [IOMP.format("136,137"), "OMP_NUM_THREADS=95"])
    assert "OMP_NUM_THREADS=95" in omp_guard.mismatch(proc, cpuset)


def test_tensor_parallel_checks_every_worker(tmp_path):
    proc, cpuset = fake_proc(tmp_path, "0-15", [IOMP.format("0,1,2"), "OMP_NUM_THREADS=3"],
                             [IOMP.format("16,17"), "OMP_NUM_THREADS=2"])
    assert omp_guard.mismatch(proc, cpuset).startswith("pid 200:")


def test_check_cli_exit_codes(tmp_path):
    good, cpuset = fake_proc(tmp_path / "a", "0-7", [IOMP.format("0,1"), "OMP_NUM_THREADS=2"])
    bad, cpuset_b = fake_proc(tmp_path / "b", "8-15", [IOMP.format("0,1"), "OMP_NUM_THREADS=2"])
    run = [sys.executable, "-I", "-S", str(MM / "core" / "omp_guard.py"), "--check"]
    assert subprocess.run([*run, good, cpuset], capture_output=True, check=False).returncode == 0  # nosec B603
    assert subprocess.run([*run, bad, cpuset_b], capture_output=True, check=False).returncode == 1  # nosec B603


def test_watch_stops_after_consecutive_strikes(monkeypatch):
    results = iter(["bad", "", "bad", "bad", "bad"])
    stopped = []
    monkeypatch.setattr(omp_guard.time, "sleep", lambda _: None)
    monkeypatch.setattr(omp_guard, "mismatch", lambda: next(results))
    monkeypatch.setattr(omp_guard, "stop", lambda: stopped.append(True))
    omp_guard.watch()
    assert stopped == [True]  # the clean check reset the count: stopped on the 5th, not the 3rd


def _main(runtime: str) -> dict:
    catalog = Catalog(MM / "models.yaml")
    m = Model(name="m", namespace="n", model_id="org/m", runtime=runtime, kind="LLMInferenceService")
    m.rt = catalog.runtime_config(runtime)
    hook = renderer.omp_guard(m)
    return yaml.safe_load("c:\n" + hook)["c"] if hook else {}


@pytest.mark.parametrize("runtime", ["intel-inference-microservices", "vllm"])
def test_cpu_vllm_gets_the_hook(runtime, tmp_path):
    command = _main(runtime)["lifecycle"]["postStart"]["exec"]["command"]
    assert command[:3] == ["sh", "-c", 'python3 -I -S -c "$0" || true']
    assert command[3] == (MM / "core" / "omp_guard.py").read_text()
    # The rendered command itself runs the guard (here one-shot, against a fake /proc).
    proc, cpuset = fake_proc(tmp_path, "8-15", [IOMP.format("0"), "OMP_NUM_THREADS=1"])
    sh = ["sh", "-c", 'python3 -I -S -c "$0" "$@"', command[3], "--check", proc, cpuset]
    assert subprocess.run(sh, capture_output=True, text=True, check=False).stdout.startswith("pid 100:")  # nosec


@pytest.mark.parametrize("runtime", ["vllm-cuda", "vllm-xpu", "openvino"])
def test_gpu_and_ovms_skip_the_hook(runtime):
    assert _main(runtime) == {}


def test_hook_never_fails_the_container():
    sh, flag, script, source = _main("vllm")["lifecycle"]["postStart"]["exec"]["command"]
    missing = [sh, flag, script.replace("python3", "no-such-python3"), source]  # an image without python3
    assert subprocess.run(missing, capture_output=True, check=False).returncode == 0  # nosec B603
