# Third-Party Programs

Intel® Inference Toolkit is licensed under the Apache License 2.0. See [LICENSE](LICENSE).

## Third-party files in this repository

| Files | Origin | License |
|---|---|---|
| `model_manager/chat-templates/tool_chat_template_hermes.jinja`<br>`model_manager/chat-templates/tool_chat_template_qwen3coder.jinja`<br>`model_manager/chat-templates/tool_chat_template_gemma4.jinja` | [vLLM](https://github.com/vllm-project/vllm), `examples/` directory, v0.28.0 | Apache License 2.0 |
| `charts/litellm-helm/` (chart 1.1.0, as vendored) | [LiteLLM](https://github.com/BerriAI/litellm) Helm chart, `deploy/charts/litellm-helm` (now `litellm/deploy/helm/litellm`) | MIT License |
| `charts/litellm-helm/charts/valkey/` (chart 2.2.4)<br>`charts/litellm-helm/charts/valkey/charts/common/` (chart 2.29.1) | [Bitnami charts](https://github.com/bitnami/charts), `bitnami/valkey` and `bitnami/common` | Apache License 2.0 |
| `charts/vllm-sr/` (chart 0.2.0) | [vLLM Semantic Router](https://github.com/vllm-project/semantic-router), `deploy/helm/semantic-router` | Apache License 2.0 |

- **vLLM chat templates:** Copyright contributors to the vLLM project. Included unmodified under the Apache License 2.0. A copy of the license is in [LICENSE](LICENSE).
- **Bitnami charts:** Copyright Broadcom. The term "Broadcom" refers to Broadcom Inc. and/or its subsidiaries. Included under the Apache License 2.0. A copy of the license is in [LICENSE](LICENSE).
- **vLLM Semantic Router chart:** Copyright contributors to the vLLM Semantic Router project. Modified as described in [charts/vllm-sr/NOTICE](charts/vllm-sr/NOTICE); the license is in [charts/vllm-sr/LICENSE](charts/vllm-sr/LICENSE).
- **LiteLLM chart:** included under the MIT License:

```text
MIT License

Copyright (c) 2023 Berri AI

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Third-party software installed by this toolkit

The toolkit does not include third-party binaries, container images or AI models. When you deploy it, it downloads them from their publishers onto your system: Python packages from PyPI, container images, the Helm charts not listed above, and models from Hugging Face. Each one is provided under its own license, and by deploying it you accept that license.

Most are under permissive open-source licenses. Some have other terms:

| Software | License |
|---|---|
| LiteLLM, Langfuse | MIT, except their enterprise directories, which are under commercial licenses |
| vLLM CUDA image (optional `vllm-cuda` runtime, NVIDIA GPUs) | Includes NVIDIA CUDA components under NVIDIA license terms |
| Llama 3.1 and 3.2 models, and the Llama 3 AWQ model (optional) | Llama 3.1 / 3.2 / 3 Community License |
| NVIDIA Nemotron models (optional) | NVIDIA Open Model License or NVIDIA Nemotron Open Model License |

Check the license of each component and model before you deploy it.
