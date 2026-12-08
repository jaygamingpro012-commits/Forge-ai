# Minecraft Forge AI: Architecture and Implementation Plan

Status: Phase 1 built and tested. Phases 2–7 planned below.

## 1. Requirements analysis

The product is an AI software engineer for Minecraft. It plans, writes, builds, debugs and packages Java plugins and mods, Bedrock add-ons and datapacks, and it can run on infrastructure the owner controls.

Constraints that shape every decision:

| Constraint | Consequence |
|---|---|
| The owner has no PC and works from a phone | Everything runs on one rented GPU machine, opened in a phone browser. The UI is phone-first. Images are built by GitHub Actions, not locally. |
| Pay-per-hour GPU | One container holds everything, so start and stop are one click. All state lives on a persistent volume (`/workspace`) so stopping the pod loses nothing. |
| The model is an existing open-weight model | The platform is independent of any single provider, but the model itself is not "trained by us". The UI and docs name the real model. |
| Open models invent APIs more often than frontier models | Version-specific retrieval (Phase 2) and real compilation with an automatic fix loop (Phases 3–5) matter more than the model choice. A build is the only proof that code works. |

## 2. System architecture

```
Phone browser
   │  HTTPS (pod proxy) + bearer token
   ▼
┌──────────────────────────── GPU pod (one container) ────────────────────────────┐
│  Web UI (static, no build step)                                                  │
│  Forge API (Starlette)                                                           │
│   ├─ Projects + files (sandboxed paths)        ├─ Chat / agent orchestrator (P4) │
│   ├─ Provider layer ──► vLLM (local, :8000)    ├─ Knowledge engine / RAG (P2)    │
│   │                 └─► optional external API  ├─ Build runner (P3, sandboxed)   │
│   └─ SQLite (+ sqlite-vec in P2)                                                 │
│  /workspace volume: forge.db, projects/, hf-cache/, docs index, build cache      │
└──────────────────────────────────────────────────────────────────────────────────┘
```

**Provider abstraction.** Everything calls `ModelProvider.stream_chat()`. The one implementation in Phase 1 speaks the OpenAI chat-completions protocol, which vLLM, SGLang, llama.cpp `llama-server`, Ollama, LM Studio and most hosted APIs all support. Providers are stored in the database; API keys are never stored, only the *name* of the environment variable that holds them.

## 3. Technology choices

| Area | Choice | Why (and where it differs from the suggested stack) |
|---|---|---|
| API | Starlette + pydantic | FastAPI is a thin layer on Starlette. Using Starlette directly keeps dependencies minimal and was testable in the build sandbox. Moving to FastAPI later is mechanical. |
| Database | SQLite (WAL) | One user, one machine, zero setup, lives on the volume. Schema is plain SQL with numbered migrations, so PostgreSQL is a port, not a rewrite, when multi-user arrives (Phase 7). |
| Vector search | sqlite-vec (Phase 2) | Same file, no extra service. pgvector when moving to PostgreSQL. |
| Job queue | In-process worker (Phase 3) | Builds are serial for one user. Redis + a queue only when remote build workers exist. |
| Frontend | Plain HTML/CSS/JS, Monaco from CDN with textarea fallback | No Node build step, nothing to compile on a phone, loads fast on mobile. React/Next.js is worth it only once the UI grows (visual builder, Phase 6). |
| Inference | vLLM | Best throughput for MoE coding models on a single GPU, OpenAI-compatible. llama.cpp supported through the same provider for CPU or small GPUs. |
| Builds | Gradle/Maven in Docker (or bubblewrap) per build, network limited to Maven repos | Generated code never runs on the host directly. |

## 4. Hardware for local inference

Prices are on-demand rates seen on RunPod in December 2026. They change often, so check before renting.

| Tier | Model (verify name on Hugging Face) | VRAM needed | Example GPU | Rough cost |
|---|---|---|---|---|
| Starter (default) | Qwen3-Coder-30B-A3B-Instruct, FP8 | ~35–40 GB | L40S / RTX 6000 Ada / A40 (48 GB) | about $0.8–1/hr |
| Budget | Qwen3-Coder-30B-A3B-Instruct, 4-bit AWQ | ~20 GB | RTX 4090 / 3090 (24 GB) | about $0.3–0.9/hr |
| Best single GPU | Qwen3-Coder-Next (80B MoE, 3B active), FP8 | ~85–90 GB | RTX Pro 6000 (96 GB), H100 NVL (94 GB) | about $2–3.5/hr |

Qwen3-Coder models are Apache-2.0 licensed. Qwen3-Coder-Next at 4-bit needs about 43–48 GB, which does not fit a 24 GB card. A typical session of 2–3 hours on the starter tier costs a few dollars. Storage for the volume (model cache + projects) is billed separately and continues while the pod is stopped.

## 5. Database design

Implemented in Phase 1:

- `projects`: id, name, description, edition (`java`/`bedrock`), mc_version, framework, timestamps
- `conversations`, `messages`: chat per project; each assistant message records provider, model, and any error
- `providers`: name, kind, base_url, model, api_key_env (name only), is_default
- `project_events`: append-only history (created, file created/updated/deleted)
- `schema_version`: migration counter

Planned:

- P2: `doc_sources`, `doc_chunks` (version range, edition, framework, source URL, embedding)
- P3: `builds` (status, tool, log path, artifact path, duration), `file_index` (symbols, imports, hashes)
- P4: `agent_runs`, `agent_steps` (role, input, output, tokens, outcome)
- P6: `deployments` (target server, artifact, authorised_by, time)
- P7: `users`, `memberships`, `audit_log`

## 6. Multi-agent design (Phase 4)

One orchestrator drives a fixed pipeline. It does not let agents chat freely, because small open models drift and loop in free-form agent chatter.

1. **Lead Architect** turns the request into a written spec and a task list (files to create or change), and asks clarifying questions when needed.
2. **Specialist developer** (Plugin, Mod, or Bedrock, picked by project edition and framework) implements one task at a time using retrieved docs and the relevant files.
3. **Build + QA** compiles or validates for real, runs tests and checks `plugin.yml` / `manifest.json`.
4. **Debugger** gets the compiler output and the files involved, and proposes a minimal diff. It gets at most 4 attempts per error signature, then stops and reports the blocker.
5. **Security** and **Performance** reviewers read the final diff (permission checks, SQL building, main-thread I/O, scheduler leaks).
6. **Documentation** writes the README, commands, permissions and config guide.

The Database Engineer is a prompt profile used by the developer step when the spec includes storage. Each step is logged to `agent_steps`, so a run can be replayed and audited.

## 7. Development workflow

Request → spec (user approves) → plan → implement task by task → build → fix loop → tests → reviews → package → docs. Every file change is a git commit in the project folder (Phase 3), so any step can be rolled back. Destructive actions (delete project, delete files, deploy) need explicit confirmation.

## 8. Major technical risks

| Risk | Mitigation |
|---|---|
| Open model invents Paper/Bedrock APIs | Version-specific RAG with source links; compile everything; the fix loop uses real compiler errors; javap/API index check for symbols (P2–P3). |
| GPU availability or price changes | The provider layer lets any OpenAI-compatible endpoint stand in. The platform runs without a GPU for editing and builds. |
| Cold start (model download on each new pod) | Model cache on the persistent volume. Only the first start downloads. |
| Generated code harming the host | Builds run in a sandbox with CPU/memory/time limits and network limited to dependency repos. Nothing generated runs in the API process. |
| Pod exposed to the internet | Mandatory access token (the app refuses to start without one), constant-time comparison, no secrets in the database. |
| Large projects overflow context | File index and retrieval of relevant files and symbols, never the whole repo (P3). |
| Phone-only owner can't debug infra | One image, one start script, all logs readable in the UI (P3 bottom panel). |

## 9. Phased plan

| Phase | Scope | Done when |
|---|---|---|
| **1 Foundation** ✅ | API, SQLite, provider layer, auth, projects, sandboxed file editing, streaming chat with project context, save code from chat into files, phone-first UI, Docker image + CI | 8 automated tests pass; UI driven end-to-end in a browser |
| 2 Knowledge | Ingest Paper/Spigot javadocs, Bedrock docs, Fabric/NeoForge docs per version; chunk + embed; retrieval in chat with source links; deprecation flags | Answers cite version-matched sources; eval set of 50 API questions |
| 3 Dev engine | Git per project, diffs and rollback, file/symbol index, sandboxed Gradle/Maven builds, Bedrock JSON/manifest validation, `.mcpack` packaging, terminal/log panel, JAR download | A Paper plugin template builds to a JAR inside the platform |
| 4 Agents | Orchestrator + roles above, approval gates, run history | "Make a /heal plugin" goes request → working JAR unattended |
| 5 Debug + tests | Crash-report and log parser, fix loop with attempt limits, MockBukkit tests, regression runs | Seeded bugs fixed automatically in a test suite |
| 6 Advanced | Visual GUI/skill-tree builder, test server (Paper in Docker), compatibility checker, authorised deploy to a server over SFTP | Plugin deployed to a test server and checked in its log |
| 7 Production | Multi-user, PostgreSQL, audit log, security audit, installer | External security review passes |

## 10. Directory structure

```
forge-ai/
├─ backend/
│  ├─ forge/
│  │  ├─ app.py            routes, auth, error handling
│  │  ├─ config.py         env-based settings
│  │  ├─ db.py             SQLite + migrations
│  │  ├─ prompts.py        system prompt with project context
│  │  ├─ providers/        model-provider abstraction
│  │  └─ services/         projects, providers, chat
│  └─ tests/               end-to-end API tests
├─ frontend/               index.html, app.js, styles.css
├─ deploy/                 Dockerfile, start.sh
├─ docs/ARCHITECTURE.md
└─ .github/workflows/      test + build image on push
```

## What is honestly not done yet

- The Docker image and GPU start script are written but have **not** been run: the build sandbox has no GPU and no internet. The first real start on a pod is their first test.
- The model currently gets no documentation retrieval (Phase 2), so it can still invent APIs. The system prompt tells it to say when it is unsure and that its code is untested.
- No builds, agents or deployment yet (Phases 3–6).
