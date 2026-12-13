# SINTU Local AI on Android / Termux

This is a free, local-only text-inference path for Android arm64. It uses the official Termux `llama-cpp` package and the official Qwen2.5-0.5B-Instruct GGUF (Q4_K_M, about 491 MB, Apache-2.0). The small model is a compatibility/bootstrap profile, not a claim of professional documentary-grade Hindi quality.

## Setup

From the SINTU repository root in Termux:

```bash
bash scripts/setup_local_ai_termux.sh
```

The script checks arm64, available RAM and free storage, installs `llama-cpp` through Termux's package manager, downloads the model to `~/.sintu/models`, and verifies the pinned SHA-256 checksum plus GGUF magic bytes before publishing the model file. Existing models are verified too; an invalid existing file is preserved and reported rather than overwritten. It does not alter `.env`, credentials, the SINTU database, or source media.

## Start

Keep this process running in a Termux session:

```bash
bash scripts/start_local_ai_termux.sh
```

The server binds only to `127.0.0.1:8080`. SINTU's existing local AI detector probes `/v1/models` and uses the OpenAI-compatible chat API automatically. No provider secret or paid API is required.

## Resource profile

The launcher detects available RAM and CPU count. It refuses to start below 900 MB available RAM, caps automatic CPU threads at four, and selects a conservative context (512 tokens below 1.2 GB available RAM, 1024 below 1.8 GB, otherwise 2048). Explicit `SINTU_LOCAL_AI_CONTEXT` and `SINTU_LOCAL_AI_THREADS` overrides remain bounded by validation. These are conservative defaults, not a claim of measured performance on every device. The model download needs at least 1.25 GB free storage for a safe temporary download.

## Verify

With the server running, the SINTU dashboard's **Local AI Runtime Diagnostics** should show the llama.cpp-compatible backend and model as READY. Also verify:

```bash
curl -fsS http://127.0.0.1:8080/v1/models
```

The canonical `scripts/termux_one_command.sh` installer now calls this same setup helper when the live RAM/storage gate passes, starts the server with the memory-aware launcher, and checks a real chat completion before reporting local inference success.

A model being downloaded or the server process starting is not an inference PASS. Run the local end-to-end smoke test from the SINTU repository root:

```bash
bash scripts/test_local_ai_termux.sh
```

It starts a separate loopback-only test server on port 18081, sends a real chat-completion request, checks for non-empty model output, and stops only the process it started. Then verify a Hindi test prompt through SINTU before marking Local AI ready.

## Upstream references

- llama.cpp Android / Termux instructions: https://github.com/ggml-org/llama.cpp/blob/master/docs/android.md
- Official Qwen model and license: https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF


## Hindi male and female neural voices (Piper)

Run `bash scripts/setup_hindi_voice.sh` to install the pinned Piper Hindi medium models:
- Male: Pratham (`hi_IN-pratham-medium.onnx`)
- Female: Priyamvada (`hi_IN-priyamvada-medium.onnx`)

The installer verifies the ONNX model SHA-256 values against the official
`rhasspy/piper-voices` v1.0.0 files, validates both Hindi model configuration files,
and updates only `PIPER_EXECUTABLE`, `PIPER_MODEL_PATH` and
`PIPER_FEMALE_MODEL_PATH` in `.env`; unrelated settings are preserved.
The models are approximately 64 MB each. The default legacy voice value `alloy`
continues to select Pratham. Use `male`/`pratham` or `female`/`priyamvada`
in `POST /api/voice`. The capabilities endpoint reports availability separately
for each speaker. If the requested female model is absent, SINTU fails explicitly
instead of silently substituting the male or eSpeak voice.

Piper is a local neural TTS engine, not a guarantee of studio-grade acting or
pronunciation. Listen to every output and verify names, numbers and emotional delivery.
eSpeak NG remains clearly labelled synthetic fallback only; it is not represented as
a natural human voice.
