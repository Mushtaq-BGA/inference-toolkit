# Configuration

[← Docs index](../README.md)

## What is this?

`config.yaml` at this repo's root holds the settings for **Intel® Inference Toolkit** —
which AI gateway to use, which KServe and LiteLLM versions to install, hostnames, and
the cluster's CPU-pinning policy.

`init inference` copies it to `env/<name>/config.inference.yaml`, and Toolkit Manager
loads that copy as Ansible extra vars:

```
-e @env/<name>/config.inference.yaml
```

### How it fits together

Each level overrides the one before it:

```
roles/<name>/defaults/main.yaml     role defaults — the baseline
        ↓
env/<name>/config.inference.yaml    toolkit settings (auth_type, litellm_*, …)
        ↓
env/<name>/global_config.yaml       Toolkit Manager settings (base_domain_name, …)
        ↓
env/<name>/nodes.yaml               the node list
        ↓
-e on the command line              one-off override
```

> [!IMPORTANT]
> `config.yaml` is checked into this repo and seeds **every** new environment. Edit
> `env/<name>/config.inference.yaml` for one environment's inference settings, such
> as `auth_type`. Toolkit Manager settings — domain, storage — belong in
> `env/<name>/global_config.yaml`. See the
> [Toolkit Manager configuration reference](https://github.com/intel/toolkit-manager/blob/main/docs/configuration/configuration.md).

### Do I need to change anything?

No. The defaults deploy a working inference stack. Reach for this file when:

| If you want to… | Change |
|---|---|
| Authenticate API clients with LiteLLM virtual keys | `auth_type: "litellm_vkey"` |
| Add LiteLLM alongside Keycloak JWT auth | `litellm_enabled: true` |
| Turn the content-safety guardrail off (on with `litellm_vkey`) | `guardrails_enabled: false` |
| Route by prompt complexity inside LiteLLM | `hybrid_router_enabled: true` |
| Route with the vLLM Semantic Router | `vllm_sr_enabled: true` |
| Apply changed LiteLLM settings to an installed release | `litellm_reconcile: true` |
| Auto-deploy catalog models during install | `llm_services_deploy_models: true` |
| Make an auto-deploy failure abort the install | `model_deploy_strict: true` |
| Pin a component version | `kserve_version`, `litellm_version`, `envoy_ai_gateway_version` |
| Change a service hostname | `inference_hostname`, `litellm_hostname`, `langfuse_hostname` |
| Change CPU pinning behaviour | `kubernetes_cpu_policy` |
| Serve models from a different namespace | `llm_services_namespace` |
| Make the shared model volume bigger | `llm_services_model_store_size` |

## AI gateway

Envoy AI Gateway sits behind the edge gateway and dispatches requests to the KServe
model backends (`AIGatewayRoute` CRDs, EPP endpoint picker), on one OpenAI-compatible URL.

```yaml
# Unset, it follows the platform Envoy Gateway: 1.10 → 1.3.0, 1.9 → 1.2.1, 1.8 → 1.1.0, 1.7 → 0.6.0.
# envoy_ai_gateway_version: "1.3.0"
envoy_ai_gateway_namespace: "envoy-ai-gateway-system"
```

## Hostnames

Every hostname defaults to a prefix on Toolkit Manager's `base_domain_name`.

| Setting | Default | Serves |
|---|---|---|
| `inference_hostname` | `inference.<base_domain_name>` | Model API with `auth_type: jwt` |
| `litellm_hostname` | `litellm.<base_domain_name>` | LiteLLM API (the model API with `auth_type: litellm_vkey`) |
| `litellm_ui_hostname` | `litellm-ui.<base_domain_name>` | LiteLLM admin UI (Keycloak sign-in) |
| `langfuse_hostname` | `langfuse.<base_domain_name>` | Langfuse UI |
| `vllm_sr_dashboard_hostname` | `vllm-sr.<base_domain_name>` | vLLM Semantic Router dashboard (when enabled) |

> [!NOTE]
> The two auth modes serve on **different** hostnames. With `routing_mode: path` in
> `global_config.yaml` the hosts are not used: the APIs are `<base_domain_name>/inference/v1`
> and `<base_domain_name>/litellm/v1`. See [Accessing Models](../getting-started/accessing-models.md).

## Keycloak

The realm and client belong to this toolkit. Toolkit Manager deploys Keycloak.

```yaml
keycloak_realm: "inference"
keycloak_client_id: "inference-client"
# keycloak_token_lifespan: 900   # JWT access token lifespan in seconds (default: 15 min)
```

`keycloak_config` runs in both auth modes: people always sign in through Keycloak.
`auth_type` only selects the credential API clients send:

```yaml
auth_type: "jwt"   # jwt (default): Keycloak JWT on inference.<domain>
                   # litellm_vkey: LiteLLM virtual key on litellm.<domain>
```

## KServe

```yaml
# kserve_version: "0.18.0"          # default: 0.21.0, or 0.18.0 with envoy_gateway_upgrade: false
# kserve_deploy_mode: "Standard"     # Standard | Knative
# kserve_namespace: "kserve"
# kserve_llmisvc_epp_image: "ghcr.io/llm-d/llm-d-router-endpoint-picker:v0.9.0"
# kserve_llmisvc_tokenizer_image: "ghcr.io/llm-d/llm-d-uds-tokenizer:vllm-v0.19.1"
```

KServe runs in **Standard** mode — direct pod-based serving. It requires cert-manager and
Envoy Gateway, both installed by Toolkit Manager. Standard is the only mode the install
supports. KServe 0.21 (with `envoy_gateway_upgrade: true`) is needed for model autoscaling.

## LiteLLM and Langfuse

LiteLLM is always deployed with `auth_type: litellm_vkey`, and optional with `jwt`
(`litellm_enabled: true`). Langfuse is deployed whenever LiteLLM is, unless
`langfuse_enabled: false`.

```yaml
# litellm_enabled: true
# langfuse_enabled: false
# litellm_version: "v1.105.7"
# litellm_namespace: "litellm"
# litellm_cache_enabled: true
# litellm_cache_ttl: 600
# litellm_allow_pod_network: true            # with Istio: let callers outside the mesh reach LiteLLM
# litellm_allowed_source_cidrs: ["<cidr>"]   # explicit source ranges instead of the pod network

# langfuse_namespace: "langfuse"
# langfuse_admin_email: "admin@<base_domain_name>"
# langfuse_admin_password: "<password>"   # default: random; set before the first install
```

The LiteLLM master key is generated at install and stored in the `litellm-master-key`
secret in the `litellm` namespace. Langfuse's admin password is `langfuse_admin_password`
when set before the first install, otherwise a random 24-character one; either way it is
stored in the `langfuse-secrets` secret (key `admin_password`) in the `langfuse` namespace,
and later installs reuse it.

An installed LiteLLM release is left as it is on later installs, except that one whose
config lacks the guardrail's guard host allowlist, or (behind an HTTP proxy) whose pod
`NO_PROXY` lacks the guard's ClusterIP or `127.0.0.1`/`localhost`, is upgraded. `litellm_reconcile: true`
upgrades it with the current settings — needed after changing the hybrid router or the
sizing on a running stack.

```yaml
# litellm_reconcile: true       # upgrade an existing release with the current settings
# guardrails_enabled: false     # content-safety guardrail; default: on with auth_type=litellm_vkey
# guardrail_model: "qwen3guard" # guard model from the catalog
```

The guardrail screens every LiteLLM request with a guard model that llm_services deploys
alongside the other models → [Guardrails](guardrails.md).

## Optional routing

Both are off by default and leave direct model calls unchanged.

```yaml
# Hybrid router: one virtual model in LiteLLM picks a model per prompt complexity tier.
# hybrid_router_enabled: true
# hybrid_router_tier_candidates:
#   SIMPLE:  [qwen3-4b]
#   COMPLEX: [qwen3-coder-30b]

# vLLM Semantic Router
# vllm_sr_enabled: true
# vllm_sr_route_models: [qwen3-4b, qwen3-coder-30b]
# vllm_sr_litellm_model_name: "semantic-router"   # with auth_type=litellm_vkey
# vllm_sr_config_override: null                   # advanced: full routing config
# vllm_sr_dashboard_enabled: true                 # default false; vllm-sr.<base_domain_name>
```

Details → [Hybrid Router](hybrid-router.md), [vLLM Semantic Router](semantic-router.md).

## CPU policy

A single switch controlling all CPU-pinning infrastructure. Dependent settings — NRI
install, kubelet flags, model annotations — are derived from it.

```yaml
kubernetes_cpu_policy: "nri-balloons"   # nri-balloons | kubelet-static | best-effort
```

| Value | Behaviour |
|---|---|
| `nri-balloons` (default) | NRI balloons resource policy — NUMA-aware pinning |
| `kubelet-static` | kubelet static CPU manager — Guaranteed QoS pinning |
| `best-effort` | No pinning, standard scheduler |

> [!WARNING]
> This must match the value the cluster was **installed** with. It decides both how
> kubelet is configured (Toolkit Manager repo) and how model manifests are rendered (this
> repo). Changing it on an existing cluster requires re-running
> `./toolkit_manager.sh install kubernetes` so kubelet is reconfigured.

Tuning, per policy:

```yaml
# nri-balloons only
# nri_reserved_cpu_list: ""            # Linux cpuset for system CPUs (auto-sized if empty)
# nri_deployment_profile: "siblings"   # siblings | minimal(8) | standard(12) | observability(16) | full(20)

# kubelet-static only
# mm_kubelet_threads_per_core: 1       # set to 1 on an SMT-disabled cluster
```

Under `kubelet-static`, model pods are rendered as Guaranteed QoS (integer `cpu`,
requests == limits) so kubelet's static CPU manager grants them exclusive whole cores.
With `full-pcpus-only` enabled (the Toolkit Manager default) a pod's `cpu` request must be a
multiple of the SMT width or kubelet rejects it with `SMTAlignmentError`; model-manager
rounds `cpu` up to satisfy this.

Full detail → [CPU Pinning & NUMA](../reference/cpu-pinning.md).

## LLM services and model deployment

```yaml
# llm_services_namespace: "llm-inference"
# llm_services_model_store_size: "200Gi"   # shared model volume
# llm_services_deploy_runtimes: true   # deploy namespace-scoped ServingRuntimes

llm_services_deploy_models: false      # run the model auto-deploy phase
# llm_services_autodeploy_models: []   # catalog models deployed whatever the line above says
# model_deploy_strict: false           # true = an auto-deploy failure aborts the install
# model_deploy_flags: ""               # extra flags for every auto-deploy invocation
```

> [!IMPORTANT]
> `llm_services_deploy_models` ships as **`false`**, overriding the role default of
> `true`. It gates the whole auto-deploy phase, so flagging a model `autodeploy: true`
> has no effect until you also set this to `true`. See
> [Auto-deploy on install](catalog.md#auto-deploy-on-install).

`llm_services_autodeploy_models` is for another toolkit that needs a model to be up — Intel®
Agent Toolkit sets its default model here. Those models, and the guardrail's guard model
when the guardrail is on (deployed first), deploy even with `llm_services_deploy_models:
false`. A name `env/<env>/models.yaml` lacks is taken from the shipped
`model_manager/models.yaml`; a name neither has stops the install. A failed deploy of these
models stops the install too, whatever `model_deploy_strict` says.

To skip every model deploy for one run, these included, use
`SKIP_MODEL_DEPLOYMENT=true ./toolkit_manager.sh install inference`; there is no
`--skip-models` option.

`llm_services_deploy_runtimes` deploys `files/runtimes/*.yaml` as namespace-scoped
`ServingRuntime`s. These are needed for `InferenceService` CRs only;
`LLMInferenceService` CRs (vLLM, OpenVINO) ignore them.

`model_deploy_flags` is appended to each `model-manager deploy <name> --wait` invocation
during auto-deploy — e.g. `"--wait-timeout 1800"` to allow longer for large models, or
`"--dry-run"` to render manifests without applying.

## Node Feature Discovery

```yaml
# nfd_enabled: true
# nfd_namespace: "node-feature-discovery"
# nfd_version: "0.17.1"
```

NFD is installed by the core repo's platform layer (`node_feature_discovery`), not by this
repo; these settings are read there, so set them in `global_config.yaml`.
On OpenShift it checks the NFD Operator instead.
NFD runs as a DaemonSet and labels every node with its hardware capabilities:

```
feature.node.kubernetes.io/cpu-cpuid.AMXBF16=true
feature.node.kubernetes.io/cpu-cpuid.AVX512F=true
feature.node.kubernetes.io/memory-numa.node_count=2
```

model-manager consumes these in `nodeAffinity` rules — notably the catalog's
`require_amx: true` default, which keeps CPU model pods off nodes without Intel® AMX
(`cpu-cpuid.AMXBF16`).
Disabling NFD means those affinity rules cannot be satisfied.

## Environment variables

`model-manager` reads these at runtime. The commonly useful ones:

| Variable | Purpose |
|----------|---------|
| `HF_TOKEN` | Hugging Face token for gated models |
| `TKM_ENV` | Environment (`env/<name>/`) the Toolkit Manager `./model-manager` wrapper uses |
| `MM_CONFIG` | Path to the model catalog (`models.yaml`) |
| `MM_CHAT_TEMPLATES` | Directory a model's relative `chat_template_file` is read from (default `model_manager/chat-templates`) |
| `MM_GLOBAL_CONFIG` | Path to Toolkit Manager's `global_config.yaml` |
| `MM_INFERENCE_HOSTNAME` | Override the endpoint hostname model-manager prints, in either auth mode |
| `MM_INFERENCE_GATEWAY` / `MM_INFERENCE_GATEWAY_NS` | Gateway a model's routes attach to (default `ai-gateway` in `llm-inference`) |
| `MM_INFERENCE_GATEWAY_SVC_NS` | Namespace of that gateway's Service, which LiteLLM calls (default: `MM_INFERENCE_GATEWAY_NS`, else `envoy-gateway-system`) |
| `MM_CPU_POLICY` | Override `kubernetes_cpu_policy` for one invocation |
| `MM_NRI_ENABLED` | Set `false` to skip NRI CPU-pinning annotations |
| `MM_PREFLIGHT` | `warn` — report a placement shortfall (CPU or GPU pre-flight) but proceed |
| `MM_SKIP_PREFLIGHT` | `1` — skip the placement pre-flight entirely |
| `MM_NRI_PREFLIGHT` | Older name for `MM_PREFLIGHT`, still accepted |
| `MM_NRI_SKIP_PREFLIGHT` | `1` — skip only the NRI placement check (the other pre-flight checks still run) |
| `MM_FORCE_REDEPLOY` | `1` — re-apply a model even if its rendered spec is unchanged |
| `MM_PREFLIGHT` / `MM_SKIP_PREFLIGHT` | `warn` — report a placement or memory pre-flight failure but proceed / `1` — skip those checks |
| `MM_HTTP_PROXY` / `MM_HTTPS_PROXY` / `MM_NO_PROXY` | Proxy for reaching Hugging Face (Hub checks, the download job, OVMS pods). `models.yaml` `network:` takes precedence; `HTTP_PROXY` / `http_proxy` etc. are the fallback |
| `SKIP_MODEL_DEPLOYMENT` | `true` — skip every model deploy (guard and requested models included) for one install run; read by the install, not by model-manager |

Run `./model-manager --help` for the full surface.
