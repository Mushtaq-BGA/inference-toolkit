"""Serving manifests rendered from templates/ ({{KEY}} placeholders)."""
from __future__ import annotations

import dataclasses
import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

from . import platform
from .config import Catalog, Model, env, gateway_ref, load_yaml, mm_path, pick, text
from .sizer import arg_value
from .ui import abort, warn

CHAT_TEMPLATE_DIR = "/etc/chat-template"
KV_CACHE_ENV = "VLLM_CPU_KVCACHE_SPACE"
KV_CACHE_GB = "${KV_CACHE_GB}"


def render(path: Path, **values: str) -> str:
    if not path.is_file():
        abort(f"Template not found: {path}")
    out = path.read_text(encoding="utf-8")
    for key, value in values.items():
        out = out.replace("{{" + key + "}}", value)
    return platform.adapt(out.rstrip("\n") + "\n")


def template(name: str) -> Path:
    return mm_path("MM_TEMPLATES", "templates") / name


def quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _list(items: list[str]) -> str:
    """Block-list items for a `key: {{X}}` placeholder; `[]` when empty (k8s rejects null)."""
    return "\n" + "\n".join(items) if items else "[]"


def inline_chat_template(m: Model) -> bool:
    """Inline Jinja ships in a ConfigMap: KServe runs the spec through Go templates and rejects {{ }}."""
    return bool(m.chat_template) and not m.chat_template.startswith("/")


def engine_args(m: Model) -> list[str]:
    """Category args < version delta < per-model args (CLI --arg is appended by the caller)."""
    return [text(a) for a in (*pick(m.cat, "args", []), *pick(m.ver, "args", []), *m.args)]


def trust_remote_code(m: Model, cli_args: list[str]) -> bool:
    return "--trust-remote-code" in (*engine_args(m), *cli_args)


def dedupe_args(args: list[str]) -> list[str]:
    """Keep the last occurrence of each flag (--k=v, --k v, --k), matching vLLM's last-wins parsing."""
    entries, i = [], 0
    while i < len(args):
        a = args[i]
        if re.match(r"--[^=]+=", a):
            entries.append((a.split("=", 1)[0], [a]))
        elif a.startswith("--") and i + 1 < len(args) and not args[i + 1].startswith("--"):
            entries.append((a, [a, args[i + 1]]))
            i += 1
        else:
            entries.append((a, [a]))
        i += 1
    last = {key: n for n, (key, _) in enumerate(entries)}
    return [t for n, (key, tokens) in enumerate(entries) if last[key] == n for t in tokens]


def args_json(m: Model, args: list[str]) -> str:
    """vLLM flags as the JSON object a launcher reads from env: a bare flag is true, several values a list."""
    out: dict = {}
    key = ""
    for a in args:
        if a.startswith("--"):
            flag, eq, value = a[2:].partition("=")
            out[flag] = value if eq else True   # a repeated flag keeps its last value, as vLLM's parser does
            key = "" if eq else flag            # --k=v is complete: a bare token after it is positional
        elif not key:
            abort(f"Model '{m.name}': runtime '{m.runtime}' takes only --flag arguments, got '{a}'.")
        else:
            prev = out[key]
            out[key] = a if prev is True else (prev if isinstance(prev, list) else [prev]) + [a]
    return json.dumps(out, separators=(",", ":"), ensure_ascii=False)


def merged_env(m: Model, cli_args: list[str], cli_env: list[str]) -> dict:
    """Env, lowest to highest: trust-remote-code offline < runtime < category < version < model < --env."""
    merged = {"HF_HUB_OFFLINE": "1"} if trust_remote_code(m, cli_args) else {}
    for layer in (pick(m.rt, "env", {}), pick(m.cat, "env", {}), pick(m.ver, "env", {}), m.env,
                  dict((p.split("=", 1)[0], p.split("=", 1)[-1]) for p in cli_env)):
        merged.update(layer)
    return merged


def effective_args(m: Model, cli_args: list[str], cli_env: list[str]) -> list[str]:
    """The engine args vLLM receives, later ones winning: category, version and model args, --arg/--tp, and on
    OpenShift the VLLM_ADDITIONAL_ARGS env, which its template appends after them (platform.adapt_llmisvc)."""
    args = [*engine_args(m), *cli_args]
    if platform.is_openshift():
        args += shlex.split(text(merged_env(m, cli_args, cli_env).get("VLLM_ADDITIONAL_ARGS", "")))
    return args


def explicit_kv_cache(m: Model, cli_args: list[str], cli_env: list[str]) -> str:
    """VLLM_CPU_KVCACHE_SPACE as set by a version, the model or --env; '' when it is the category's ${KV_CACHE_GB}."""
    value = text(merged_env(m, cli_args, cli_env).get(KV_CACHE_ENV, ""))
    return "" if KV_CACHE_GB in value else value


def category_kv_cache(m: Model) -> str:
    """The category's kv_cache_gb, which fills its ${KV_CACHE_GB}."""
    return text(pick(pick(m.cat, "defaults", {}), "kv_cache_gb", 8))


def profile_env(m: Model, args: list[str]) -> dict:
    """The runtime's profile for the TP in args (runtime profile.ids), as env; {} where it names none."""
    profile = pick(m.rt, "profile", {})
    tp = text(arg_value(args, "--tensor-parallel-size")) or "1"
    ids = {text(k): text(v) for k, v in pick(profile, "ids", {}).items()}
    if not profile or tp == "1" or not pick(m.container, "args_env"):   # no launcher (OpenShift): no profile
        return {}
    if tp not in ids:
        warn(f"Runtime '{m.runtime}' names no profile for tensor parallel size {tp}; its launcher picks one.")
        return {}
    return {text(pick(profile, "env")): ids[tp]}


def _env(m: Model, catalog: Catalog, cli_args: list[str], cli_env: list[str], base: dict | None = None,
         low: dict | None = None) -> str:
    """low, then merged_env, then base: the launcher's args (args_env), which env may not set."""
    merged = {**(low or {}), **merged_env(m, cli_args, cli_env)}
    for k in sorted(set(merged) & set(base or {})):  # the launcher's args: set them with args:/--arg instead
        abort(f"Model '{m.name}': {k} is built from the engine args, so it cannot be set through env; "
              "set the engine args with args: or --arg instead.")
    merged.update(base or {})
    kv_gb = m.kv_cache_gb or category_kv_cache(m)
    items = [f"        - name: {k}\n          value: "
             f"{quote(text(v).replace(KV_CACHE_GB, kv_gb).replace('${MODEL_ID}', m.model_id))}"
             for k, v in sorted(merged.items())]
    if m.runtime == "openvino":  # OVMS fetches inside the serving pod, so it needs proxy + token there
        items += [f"        - name: {k}\n          value: {quote(v)}" for k, v in proxy_env(catalog)]
    # The IIM launcher refuses a gated model without HF_TOKEN, even with the weights on /mnt/models
    if os.environ.get("HF_TOKEN") and (m.runtime == "openvino"
                                       or (m.gated and m.runtime == "intel-inference-microservices")):
        items.append("        - name: HF_TOKEN\n          valueFrom:\n            secretKeyRef:\n"
                     "              name: hf-token\n              key: token")
    return _list(items)


def proxy_env(catalog: Catalog) -> list[tuple[str, str]]:
    pairs = (("HTTP_PROXY", catalog.http_proxy), ("HTTPS_PROXY", catalog.https_proxy), ("NO_PROXY", catalog.no_proxy))
    return [(k, v) for key, v in pairs if v for k in (key, key.lower())]


def _affinity(node: str, require_amx: bool) -> str:
    """Required node affinity: --node pins (as every pre-flight check assumes), and AMX catalogs need AMX nodes."""
    match = ([("feature.node.kubernetes.io/cpu-cpuid.AMXBF16", "true")] if require_amx else []) + \
        ([("kubernetes.io/hostname", node)] if node else [])
    if not match:
        return ""
    lines = ["    affinity:", "      nodeAffinity:", "        requiredDuringSchedulingIgnoredDuringExecution:",
             "          nodeSelectorTerms:", "            - matchExpressions:"]
    for key, value in match:  # quoted: a node name cannot inject YAML
        lines += [f"                - key: {key}", "                  operator: In", "                  values:",
                  f"                    - {json.dumps(value)}"]
    return "\n".join(lines)


def _annotations(annotations: dict, kind: str) -> str:
    pad = "  " if kind == "LLMInferenceService" else "    "
    return f"{pad}annotations:\n" + "".join(
        f"{pad}  {k}: {quote(v) if v.isdigit() or v in ('true', 'false') else v}\n" for k, v in annotations.items())


def _volumes(m: Model) -> tuple[str, str]:
    """volumeMounts and volumes: the inline chat template's ConfigMap and, on GPU runtimes, a memory-backed
    /dev/shm (NCCL needs more shared memory for tensor parallelism than the container's 64Mi)."""
    mounts, volumes = [], []
    if inline_chat_template(m):
        mounts.append(f"          - name: chat-template\n            mountPath: {CHAT_TEMPLATE_DIR}\n"
                      "            readOnly: true\n")
        volumes.append(f"      - name: chat-template\n        configMap:\n          name: {m.name}-chat-template\n")
    shm = text(pick(m.rt, "shm_size")) if m.gpu else ""
    if shm:
        mounts.append("          - name: shm\n            mountPath: /dev/shm\n")
        volumes.append(f"      - name: shm\n        emptyDir:\n          medium: Memory\n          sizeLimit: {shm}\n")
    if not mounts:
        return "", ""
    return "        volumeMounts:\n" + "".join(mounts), "    volumes:\n" + "".join(volumes)


def gpu_toleration(m: Model, indent: int) -> str:
    """The toleration for the taint GPU nodes carry, at a pod spec's indent; empty on CPU."""
    key = text(pick(m.rt, "accelerator_toleration_key")) if m.gpu else ""
    pad = " " * indent
    return f"{pad}tolerations:\n{pad}  - key: {key}\n{pad}    operator: Exists\n{pad}    effect: NoSchedule" if key else ""


def _gpu(m: Model, affinity: str) -> tuple[str, str]:
    """The accelerator line appended to requests and limits, and the toleration; both empty on CPU."""
    if not m.gpu:
        return "", ""
    toleration = gpu_toleration(m, 4)
    return f'\n            {m.accel_resource}: "{m.gpus}"', ("\n" if affinity and toleration else "") + toleration


def device_groups(m: Model) -> str:
    """The pod's supplementalGroups (the host's render/video GIDs, runtime `device_groups`); empty on CPU."""
    gids = [text(g) for g in pick(m.rt, "device_groups", [])] if m.gpu else []
    return "\n      supplementalGroups: [" + ", ".join(gids) + "]" if gids else ""


# Standalone default; the install always sets MM_PROMETHEUS_URL from observability_namespace.
PROMETHEUS_URL = "http://kube-prometheus-stack-prometheus.monitoring.svc.cluster.local:9090"


def _llmisvc_replicas(m: Model) -> str:
    """spec.replicas, or spec.scaling with a KEDA trigger on the runtime's signal (KServe makes the
    ScaledObject). The CRD rejects both together. Model.check made both names DNS labels, safe in PromQL."""
    if not m.autoscaled:
        return f"  replicas: {m.replicas}"
    query = m.scale_query.replace("$namespace", m.namespace).replace("$model", m.name)
    return "\n".join([
        "  scaling:", f"    minReplicas: {m.min_replicas}", f"    maxReplicas: {m.max_replicas}", "    keda:",
        "      pollingInterval: 15", "      triggers:", "        - type: prometheus", "          metadata:",
        f"            serverAddress: {quote(os.environ.get('MM_PROMETHEUS_URL') or PROMETHEUS_URL)}",
        f"            query: {quote(query)}", f"            threshold: {quote(m.scale_target)}"])


def live_scaling(m: Model, spec: dict) -> Model:
    """m with the live spec's replica count or autoscaling range: the inverse of _llmisvc_replicas (and of an
    InferenceService's predictor.minReplicas)."""
    if m.kind != "LLMInferenceService":
        return dataclasses.replace(m, replicas=text(pick(pick(spec, "predictor", {}), "minReplicas", m.replicas)))
    scaling = pick(spec, "scaling", {})
    metadata = pick((pick(pick(scaling, "keda", {}), "triggers", []) or [{}])[0], "metadata", {})
    # The query too: switching to a fixed count leaves m.scale_query empty.
    return dataclasses.replace(m, replicas=text(pick(spec, "replicas", m.replicas)),
                               min_replicas=text(pick(scaling, "minReplicas")),
                               max_replicas=text(pick(scaling, "maxReplicas")),
                               scale_target=text(pick(metadata, "threshold")),
                               scale_query=text(pick(metadata, "query")) or m.scale_query)


def _fill(value: Any, m: Model) -> str:
    return text(value).replace("$model", m.name)


def omp_guard(m: Model) -> str:
    """The main container's postStart hook that starts core/omp_guard.py; vLLM on CPU only (GPU and OVMS skip it)."""
    if m.gpu or not m.serves_vllm:
        return ""
    source = (Path(__file__).parent / "omp_guard.py").read_text(encoding="utf-8")
    # `|| true`: a failed postStart hook kills the container, the guard must never do that.
    command = ["sh", "-c", 'python3 -I -S -c "$0" || true', source]
    return ("        lifecycle:\n          postStart:\n            exec:\n"
            f"              command: {json.dumps(command)}\n")


def _engine(m: Model) -> dict:
    """Command, probe paths and user of the main container: the runtime's own, or KServe's vLLM defaults."""
    c = m.container
    command = [_fill(a, m) for a in pick(c, "command", [])]
    return {"COMMAND": f"        command: {json.dumps(command)}\n" if command else "",
            "READY_PATH": _fill(pick(c, "ready_path", "/health"), m),
            "LIVE_PATH": _fill(pick(c, "live_path", "/health"), m), "RUN_AS": m.run_as_user, "OMP_GUARD": omp_guard(m),
            "STARTUP_FAILURES": text(pick(c, "startup_failures", 120)), "STARTUP_PERIOD": text(pick(c, "startup_period", 10)),
            "STARTUP_TIMEOUT": f"\n          timeoutSeconds: {text(pick(c, 'startup_timeout'))}" if pick(c, "startup_timeout") else ""}


def _scheduler() -> str:
    """spec.router.scheduler: MM_EPP_CONFIG (an EndpointPickerConfig as JSON), "kserve" for KServe's built-in
    config, else templates/epp-config.yaml (not on OpenShift AI, whose router image version we do not pin)."""
    value = env("MM_EPP_CONFIG", "").strip()
    if value == "kserve" or (not value and platform.is_openshift()):
        return " {}"
    try:
        config = json.loads(value) if value else load_yaml(template("epp-config.yaml"))
    except json.JSONDecodeError as e:
        abort(f"Invalid MM_EPP_CONFIG: {e}")
    if not isinstance(config, dict) or config.get("kind") != "EndpointPickerConfig":
        abort("Invalid EPP config: expected an EndpointPickerConfig object.")
    return "\n      config:\n        inline: " + json.dumps(config, separators=(",", ":"), ensure_ascii=False)


def manifest(m: Model, catalog: Catalog, o, annotations: dict, cpu: str, cli_args: list[str]) -> str:
    """The LLMInferenceService / InferenceService for m. cli_args already carries any --tp injection."""
    args = engine_args(m) + (["--max-model-len", m.max_model_len] if m.max_model_len else [])
    if m.kind == "LLMInferenceService" and m.container:
        if platform.is_openshift():  # OpenShift AI's template starts vLLM itself (see platform.adapt_llmisvc)
            abort(f"Runtime '{m.runtime}' is not supported on OpenShift: its LLMInferenceService template "
                  "starts vLLM.")
        if m.chat_template and not m.serves_vllm:
            abort(f"Model '{m.name}': chat_template applies to vLLM only, not runtime '{m.runtime}'.")
        args = [_fill(a, m) for a in pick(m.container, "args", [])] + args
    elif m.kind == "LLMInferenceService":
        args += ["--served-model-name", m.name]
    if m.chat_template and m.kind == "LLMInferenceService":  # vLLM only: other containers aborted above
        path = f"{CHAT_TEMPLATE_DIR}/chat_template.jinja" if inline_chat_template(m) else m.chat_template
        args += ["--chat-template", path]
    args, base_env = args + cli_args, {}
    low_env = profile_env(m, args)
    if args_env := text(pick(m.container, "args_env")):  # only an LLMInferenceService runtime has a container
        args, base_env = [], {args_env: args_json(m, args)}  # no CLI args; args_json keeps each flag's last value
    else:
        args = dedupe_args(args)
    common = {
        "MODEL_NAME": m.name, "NAMESPACE": m.namespace, "MODEL_URI": m.uri, "CPU": cpu, "MEMORY": m.memory,
        "REPLICAS": m.replicas, "ARGS": _list([f"        - {quote(a)}" for a in args]),
        "ENV": _env(m, catalog, cli_args, o.env, base_env, low_env),
        "NRI_ANNOTATIONS": _annotations(annotations, m.kind) if annotations else "",
        "AFFINITY": _affinity(m.node, catalog.require_amx and not m.gpu),
        "EXTRA_LABELS": "".join(f"\n    {p.split('=', 1)[0]}: {quote(p.split('=', 1)[1])}" for p in o.label),
    }
    if m.kind == "LLMInferenceService":
        mounts, volumes = _volumes(m)
        gpu_limit, tolerations = _gpu(m, common["AFFINITY"])
        gateway, gateway_ns = gateway_ref()
        # GPU pods get no CPU limit, which makes them Burstable: kubelet's static CPU manager then never
        # gives them exclusive cores (full-pcpus-only would refuse an odd count with SMTAlignmentError).
        cpu_limit = "" if m.gpu else f'\n            cpu: "{cpu}"'
        return platform.adapt_llmisvc(render(
            template("llm-inference-service.yaml"), **common, **_engine(m), IMAGE=m.image,
            SIZING_ANNOTATIONS="".join(["\n  annotations:"] * bool(m.sizing)
                                       + [f"\n    {k}: {quote(v)}" for k, v in m.sizing.items()]),
            SCALING=_llmisvc_replicas(m), SCHEDULER=_scheduler(),
            GATEWAY_NAME=gateway, GATEWAY_NAMESPACE=gateway_ns, CHAT_TEMPLATE_MOUNT=mounts,
            CHAT_TEMPLATE_VOLUME=volumes, SUPPLEMENTAL_GROUPS=device_groups(m), GPU_RESOURCE=gpu_limit, TOLERATIONS=tolerations, CPU_LIMIT=cpu_limit))
    if m.kind == "InferenceService":
        return render(template("inference-service.yaml"), **common, MODEL_ID=m.model_id, PVC_NAME=catalog.pvc,
                      MODEL_FORMAT=text(pick(m.rt, "format")) or "openvino",
                      RUNTIME_NAME=text(pick(m.rt, "runtime_name")) or f"{m.runtime}-runtime")
    abort(f"Unknown model kind: {m.kind}")
