# Runtimes

[← Docs index](../README.md)

## What is it?

A **runtime** is the engine that actually serves a model. Five are supported; pick one
per model in the catalog, or at deploy time with `--server <name>` (alias `--runtime`):

| Runtime | Use case | Key optimizations |
|---------|----------|-------------------|
| **Intel® Inference Microservices** (`intel-inference-microservices`, the default) | LLMs, VLMs, embedding, reranking | Intel® Inference Microservices images: Intel-validated vLLM profiles per model |
| **vLLM** (`vllm`, CPU) | LLMs, VLMs, embedding, reranking | Upstream vLLM CPU images; NUMA auto-bind, AMX kernels, prefix caching, chunked prefill |
| **vLLM on NVIDIA GPU** (`vllm-cuda`) | LLMs, VLMs | GPU tensor parallelism |
| **vLLM on Intel® Arc™ Pro B-Series GPUs** (`vllm-xpu`) | LLMs | Intel XPU build of vLLM, non-root |
| **OpenVINO (OVMS)** (`openvino`) | Embedding, reranking, INT4/INT8 LLMs | OpenVINO IR, MediaPipe graph |

Each engine is configured **once**, in the `runtimes:` section at the bottom of
`models.yaml` (edit the environment's copy, `env/<env>/models.yaml`). That is where you
define the available versions and their container images, the settings shared by every
model on that engine, and the per-workload (category) defaults — CPU, memory, engine
flags, and env vars. Keeping it in one place
means the full picture of what a server runs with is easy to see and to change.

Models then opt into a runtime and version through their
[server binding](catalog.md#choose-which-server-and-version-a-model-may-use).

## How settings combine

Every level overrides the one before it:

```
env   = runtime common env  +  category env  +  version env delta  +  per-model env  +  --env
args  = category args       +  version args delta  +  per-model args  +  --arg  (+ --tp)
image = the selected version's image                 (or per-model `image:`)
```

When the same flag appears twice in `args`, the last one wins, so a per-model or `--arg`
value replaces the category's.

Two additions sit outside those levels: a model with `--trust-remote-code` starts from
`HF_HUB_OFFLINE=1` (lowest; the download already fetched its code), and OpenVINO pods also get
the proxy settings and, when a Hugging Face token is set, `HF_TOKEN` from the `hf-token` Secret.

Version selection, highest precedence first:

```
--server-version   >   the model's version (servers default, or server_version)   >   the runtime's default_version
```

## Intel® Inference Microservices

The default runtime. It runs the [Intel® Inference Microservices](https://hub.docker.com/u/intel)
launcher (`python3 -m inference_runtime.cli serve`), which picks a tuned vLLM profile for
the model and then starts vLLM. Catalog models with their own Intel® Inference Microservices image set it with
`image:` (e.g. `intel/inference-xeon-qwen-qwen3-4b:0.2.0`) and get that model's Intel profile.
Every other model runs on the base image `intel/inference-xeon-base:0.2.0` with its
generic bf16 profile.

```yaml
runtimes:
  intel-inference-microservices:
    image: "docker.io/intel/inference-xeon-base:0.2.0"
    categories:
      llm:    { args: [--max-model-len, auto], defaults: { cpu: 8,  memory: "32Gi", kv_cache_gb: 16 } }
      vlm:    { args: [--max-model-len, auto], defaults: { cpu: 16, memory: "48Gi", kv_cache_gb: 16 } }
      embed:  { defaults: { cpu: 6, memory: "8Gi", kv_cache_gb: 2 } }
      rerank: { defaults: { cpu: 6, memory: "8Gi", kv_cache_gb: 2 } }
```

The launcher takes no command-line arguments. The plumbing in
`model_manager/runtimes/intel-inference-microservices/values.yaml` sets `container.args_env: INFERENCE_ENGINE_ARGS`, so
the vLLM args (category, model and `--arg`) reach it as one JSON object and are applied
after the profile. `INFERENCE_MODEL_ID` is set from `model_id`, the weights are read from
`/mnt/models`, and `HF_HUB_OFFLINE=1` keeps the launcher off the Hub. Memory is
`weights + kv_cache_gb + headroom`. The launcher does not change CPU placement: vLLM binds
its threads inside the cores the NRI balloon gives the pod.

**Profile per tensor parallel size.** Each image ships a profile per TP (1, 2, 4), and the
launcher picks the TP1 one unless told otherwise. With `--tp 2` or `--tp 4`, model-manager sets
`INFERENCE_PROFILE_ID` to `vllm-xeon-bf16-tp2` or `-tp4` (`profile.ids` in
`runtimes/intel-inference-microservices/values.yaml`), so vLLM runs that TP's tuned settings. Other sizes keep the
launcher's choice, with a warning; `env: { INFERENCE_PROFILE_ID: ... }` on a model picks one by hand.

> [!NOTE]
> The 0.2.0 images run vLLM 0.33.0. Gated repos (Llama) need `HF_TOKEN`.

## vLLM

A **versioned** runtime, selected with `--server vllm`. Adding a new engine version is a new entry under `versions:` —
no code changes.

```yaml
runtimes:
  vllm:
    default_version: "0.28.0"
    env: { ... }                 # applied to every vLLM pod
    versions:
      "0.28.0":                  # the default
        image: "docker.io/vllm/vllm-openai-cpu:v0.28.0"
      "0.33.0":                  # opt-in: its KV check counts page cache as used, large models can fail
        image: "docker.io/vllm/vllm-openai-cpu:v0.33.0"
      "0.19.1":                  # opt-in, compatibility only: vLLM advisories fixed in 0.31+
        image: "docker.io/vllm/vllm-openai-cpu:v0.19.1"
        # optional env:/args: DELTAS on top of the common env and category args
    categories:
      llm:    { defaults: { cpu: 8,  memory: "16Gi", kv_cache_gb: 8 } }
      embed:  { defaults: { cpu: 6,  memory: "16Gi", kv_cache_gb: 16 } }
      rerank: { defaults: { cpu: 6,  memory: "16Gi", kv_cache_gb: 16 } }
      vlm:    { defaults: { cpu: 16, memory: "48Gi", kv_cache_gb: 8 } }
```

**Adding a version:** copy an existing entry, change the key and `image`, deploy a model
against it with `--server-version` (a model using the `servers:` form must list the version
first; `--as <name>` keeps the current deployment running), then promote it by moving
`default_version`.

> [!WARNING]
> Per-version `args:` deltas must suit the models that will use them. MoE-only flags
> such as `--enable-expert-parallel` **crash dense models**.

### CPU KV cache

`VLLM_CPU_KVCACHE_SPACE` is deliberately **not** in the shared `env:` — it is set
per-category from that category's `kv_cache_gb`, so each workload class sizes its CPU KV
cache appropriately.

`embed` and `rerank` do no autoregressive generation, but vLLM CPU still sizes a KV cache
at startup: without the variable it needs most of the NUMA node's memory free, and crashes
when an LLM already runs on that node. So they set it too, from `kv_cache_gb: 16`.

Env values in the runtime, category, version and model layers can use two placeholders, which
are filled in when the manifest is rendered: `${KV_CACHE_GB}` (the category's `kv_cache_gb`) and
`${MODEL_ID}` (the model's Hugging Face `model_id`; the `intel-inference-microservices` runtime uses it for
`INFERENCE_MODEL_ID`).

### Plumbing

Low-level, stable settings live in `model_manager/runtimes/vllm/values.yaml` and are
merged in at load time. `models.yaml` wins on any key clash.

```yaml
device: cpu
kind: LLMInferenceService
routing: epp                 # embed/rerank models use direct instead
autoscaling:                 # KEDA signal: waiting requests per replica
  query: 'sum(vllm:num_requests_waiting{namespace="$namespace",model="$model"})'
  scale_target: 2
```

### vLLM on NVIDIA GPU (`vllm-cuda`)

The GPU engine is configured the same way under `runtimes.vllm-cuda` (per-category
`defaults` add `gpus`, the per-pod GPU count). Its plumbing in
`model_manager/runtimes/vllm-cuda/values.yaml` selects the GPU render path:

```yaml
device: gpu                                 # accelerator limits, /dev/shm, toleration, no CPU pinning
kind: LLMInferenceService
routing: epp
accelerator_resource: nvidia.com/gpu        # extended resource the pod requests, `gpus` per pod
accelerator_toleration_key: nvidia.com/gpu  # taint GPU nodes commonly carry (NoSchedule)
shm_size: 10Gi                              # /dev/shm for NCCL tensor parallelism
```

`vllm-cuda` defines no autoscaling signal, so its models run with a fixed `replicas`.

A runtime for another accelerator uses the same keys with that accelerator's image and
resource, for example `vllm-xpu` below with `gpu.intel.com/xe` from the Intel GPU device plugin. See
[Deploy on GPU nodes](../getting-started/deploy-models.md#deploy-on-gpu-nodes) for the GPU
pre-flight and what changes in the rendered manifest.

### vLLM on Intel® Arc™ Pro B-Series GPUs (`vllm-xpu`)

A GPU runtime like `vllm-cuda`, for Intel® Arc™ Pro B-Series (Battlemage) GPUs, using the XPU
build of vLLM. It is flat (no version axis: `image:` is the one image every model runs) and an
`LLMInferenceService`, so it gets the gateway route, the `Ready` condition that `--wait` and
Headlamp read, and the same GPU pre-flight as `vllm-cuda`. Config lives under
`runtimes.vllm-xpu`; the plumbing in `model_manager/runtimes/vllm-xpu/values.yaml`:

```yaml
image: "vllm/vllm-openai-xpu:v0.33.0"
device: gpu
kind: LLMInferenceService
routing: epp
accelerator_resource: gpu.intel.com/xe   # extended resource the Intel GPU device plugin advertises
shm_size: 16Gi                           # /dev/shm for tensor-parallel workers
device_groups: [44, 990]                 # GIDs of the GPU nodes' render and video groups
wait_timeout: 3600                       # default --wait-timeout: first start compiles XPU kernels
container:                               # the XPU image's own entrypoint, args and probes
  command: ["python3", "-m", "vllm.entrypoints.openai.api_server"]
  args: ["--model", "/mnt/models", "--served-model-name", "$model", "--host", "0.0.0.0", "--port", "8000"]
  run_as_user: 1000
  chat_template: true                    # this is vLLM: --chat-template applies
  startup_failures: 180                  # 180 x 20s
  startup_period: 20
  startup_timeout: 10
```

A model sets `gpus` (per pod; also the default `--tensor-parallel-size`):

```yaml
- name: vllm-xpu-llama-3-1-8b
  model_id: meta-llama/Llama-3.1-8B-Instruct
  runtime: vllm-xpu
  gpus: 1
```

- **Non-root.** The pod runs as `runAsNonRoot` (uid 1000) with `supplementalGroups` from
  `device_groups`, so it can open `/dev/dri/renderD*` under the restricted Pod Security level.
  The `render` group has no fixed GID: set your GPU nodes' in `runtimes.vllm-xpu.device_groups`
  in `models.yaml` (`getent group render video` on the node).
- **No driver install.** The `xe` kernel driver ships with the Linux kernel, and the userspace
  stack is in the image. A node needs a kernel and firmware recent enough for the card, and the
  [Intel GPU device plugin](https://github.com/intel/intel-device-plugins-for-kubernetes) so it
  advertises `gpu.intel.com/xe` (see
  [toolkit-manager#134](https://github.com/intel/toolkit-manager/pull/134)).
- **Where it deploys.** The pod requests `gpu.intel.com/xe`; the GPU pre-flight refuses the
  deploy when no Ready node advertises it. This works on mixed NVIDIA and Intel clusters.
- **Remote code is per model.** The category args do not set `--trust-remote-code`; add it to a
  model's `args` only where the model needs it.
- **Fixed replicas.** Like `vllm-cuda`, it defines no autoscaling signal.
- **Not on OpenShift.** Its own `container` is refused there, as for OpenVINO: OpenShift AI's template starts vLLM itself.
- **Single-GPU catalog models.** The shipped models use one GPU. Tensor parallelism (`gpus` > 1)
  needs oneCCL's `pidfd_getfd`, which the default seccomp profile may block on the Intel® Arc™ Pro B70.

## OpenVINO (OVMS)

A **flat** runtime — there is no version axis. `server_version` does not apply, and
requesting one with `--server-version` aborts with a clear message.

```yaml
runtimes:
  openvino:
    env: {}
    categories:
      llm:    { defaults: { cpu: 8, memory: "16Gi" } }
      embed:  { defaults: { cpu: 6, memory: "12Gi" } }
      rerank: { defaults: { cpu: 6, memory: "12Gi" } }
```

Plumbing in `model_manager/runtimes/openvino/values.yaml`:

```yaml
image: "openvino/model_server:2026.4.1"   # serving and weights download
device: cpu
kind: LLMInferenceService
routing: epp                              # KServe's scheduler picks a replica per request
container:                                # OVMS replaces KServe's vLLM command
  command: ["/ovms/bin/ovms"]
  args: ["--config_path", "/mnt/models/config_all.json", "--rest_port", "8000", "--port", "9000", "--metrics_enable"]
  ready_path: /v2/models/$model/ready     # Ready once the graph is loaded
  live_path: /v2/health/live
  run_as_user: 5000                       # also owns the downloaded files
autoscaling:                              # KEDA signal: in-flight requests per replica
  query: 'sum(ovms_current_graphs{namespace="$namespace",model="$model"})'
  scale_target: 4
```

A runtime without `container` runs KServe's default vLLM command. The download job
writes the servable and its `config_all.json` to the model's folder, which KServe mounts
read-only at `/mnt/models`.

Because of that custom `container`, OpenVINO models are refused on OpenShift (OpenShift
AI's `LLMInferenceService` template starts vLLM itself), and so is an OpenVINO model that
sets `chat_template` / `chat_template_file`, which are vLLM flags.

### `weight_format` — only for raw Hugging Face repos

`weight_format` is a **conversion** knob for `ovms --pull`, set per category. Use it
(`int8`, `int4`, `fp16`, …) only when `model_id` points at a raw Hugging Face repo that
must be converted and quantized to OpenVINO IR.

> [!IMPORTANT]
> Leave it **unset** for models already published as OpenVINO IR (the `OpenVINO/*`
> repos). Passing `--weight-format` to an already-converted model makes `ovms --pull`
> abort with *"unsupported for OpenVINO models"*.

### API paths

Clients always use the OpenAI `/v1/` paths, which OVMS serves directly. See
[Inference Request Flow](../reference/request-flow.md).

## Which kind of Kubernetes object?

The runtime's `kind` decides what `model-manager` creates:

| Runtime | Object | Template |
|---|---|---|
| `intel-inference-microservices`, `vllm`, `vllm-cuda`, `vllm-xpu` | `LLMInferenceService` | `model_manager/templates/llm-inference-service.yaml` (Intel® Inference Microservices with the runtime's `container`) |
| `openvino` | `LLMInferenceService` | the same template, with the runtime's `container` |
| A runtime with `kind: InferenceService` | `InferenceService` | `model_manager/templates/inference-service.yaml`, with the `ClusterServingRuntime` under `model_manager/runtimes/<name>/` |

All shipped runtimes use `LLMInferenceService`. For a runtime with
`kind: InferenceService`, `model-manager` installs its `ClusterServingRuntime` on first use
from `model_manager/runtimes/<name>/serving-runtime.yaml` (or `runtime.yaml`, or the file
named by `serving_runtime_manifest`), and updates it when the image changes.

A model that moves from an `InferenceService` (created by model-manager) to an `LLMInferenceService` runtime replaces its old object on the next deploy (or undeploy). The other direction is not handled: undeploy the model before moving it to an `InferenceService` runtime.
