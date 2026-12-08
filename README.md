# Minecraft Forge AI

A self-hosted AI development platform for Minecraft plugins, mods and add-ons. It runs an open-weight coding model (default: Qwen3-Coder-30B-A3B) on a GPU you rent, and you use it from your phone's browser.

**Phase 1 (this release):** projects, a file editor, streaming AI chat that knows your project's edition, version, framework and files, one-tap "Save to project" for code the AI writes, swappable model providers, and token login. See `docs/ARCHITECTURE.md` for the full plan (knowledge base, builds, agents, debugging, deployment).

## Run it with no PC (phone only)

1. **Put the code on GitHub.** Create a repository and upload this folder. On every push to `main`, GitHub Actions runs the tests and builds the image `ghcr.io/<your-github-name>/forge-ai:latest`. Under Packages in your GitHub profile, set the package to public (or give RunPod a registry login).
2. **Create a RunPod pod.** Choose a 48 GB GPU (L40S, RTX 6000 Ada or A40) and:
   - Container image: `ghcr.io/<your-github-name>/forge-ai:latest`
   - Volume: 100 GB mounted at `/workspace` (holds the model download and your projects)
   - Expose HTTP port: `7860`
   - Environment variable `FORGE_AUTH_TOKEN`: a long random password
3. **Open it.** Use Connect → HTTP 7860 and enter your token. The first start downloads the model (roughly 30 GB), so the model status shows "Unreachable" for several minutes, then turns green.
4. **Stop the pod when you're done.** Your projects stay on the volume. Storage keeps costing a little while the pod is stopped.

## Settings (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `FORGE_AUTH_TOKEN` | *(required)* | Login token. The app won't start without one. |
| `FORGE_MODEL_NAME` | `Qwen/Qwen3-Coder-30B-A3B-Instruct-FP8` | Hugging Face model vLLM serves |
| `FORGE_MAX_MODEL_LEN` | `65536` | Context length |
| `FORGE_VLLM_ARGS` | | Extra `vllm serve` flags |
| `FORGE_SKIP_MODEL` | `0` | `1` = don't start vLLM (use an external provider instead) |
| `FORGE_DATA_DIR` | `/workspace/forge-data` | Database and projects |

You can add other model servers (llama.cpp, Ollama, or an optional hosted API) in **Model settings** in the UI. For a hosted API, put its key in an environment variable and enter that variable's name, never the key itself.

## Develop and test

```bash
pip install -r requirements-dev.txt
cd backend && python -m pytest -q tests
FORGE_AUTH_TOKEN=dev python -m forge   # http://localhost:7860
```
