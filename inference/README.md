# Optional inference replay

This is separate from the standard-library offline reproduction. No credentials, GPU or model calls are needed for the latter. The runner reconstructs the exact 720 historical interpreter/Direct root requests (three models × 120 inputs × two routes) from synthetic input text and frozen provider templates; it reconstructs Review using the current run's validated interpreter candidate, never a historical candidate. All template and root wire commitments are checked. The request settings are matched as requested; hosted model snapshots are not independently verified.

## Preflight (no calls)

    python -B inference/runner.py --run openai-repeat-1
    python -B -m unittest discover -s tests -v

Run IDs are qwen-repeat-1 through qwen-repeat-3, openai-repeat-1 through openai-repeat-3, anthropic-repeat-1 through anthropic-repeat-3, and anthropic-interpreter-cap-2400. Each repeat has 360 planned cells; sensitivity has 240 and reuses original Direct in scoring. 

## Opt-in live execution

Use Linux with Python 3.10+ (the journal uses POSIX file locking). Supply provider keys via environment variables OPENAI_API_KEY or ANTHROPIC_API_KEY, never on the command line. Before executing, verify access to the exact historical model ID and current prices; no substitution is performed. Hosted accounting uses conservative estimates of $2.50 per million input and $10 per million output tokens, with aggregate caps of $15 OpenAI and $30 Anthropic across all runs in the same evidence root. These are accounting assumptions, not a guarantee of billing; configure provider-side limits and monitor actual usage.

    python -B inference/runner.py --run openai-repeat-1 --execute --confirm-billing --confirm-rate-ceiling --evidence-root ../new-replay

Use the same root and --resume for later runs or interrupted runs after inspecting the previous charges. Unknown responses retain their reservations. A format-invalid output receives at most one format-repair attempt; no semantic retries are permitted. An unavailable interpreter result prevents Review. Model identity and service tier mismatches stop the run. The append-only journal retains raw requests and observed responses, not API headers. Keep the evidence root private.

## Local Qwen

Use Qwen/Qwen3.5-27B, weight and tokenizer revision 5b7fa443bfe9ce691e9e3309eaef4355f251820d, bfloat16, no quantization, vLLM 0.31.0, original A100 80 GB configuration. The original model-file hashes appear in evidence/holdout-model-settings.json; verify the downloaded snapshot against them. Repetitions used a newer NVIDIA driver; the full historical runtime is not guaranteed to be available. The frozen third-party dependency versions are in qwen-requirements.txt (excluding the private study package); use Python 3.12.3, PyTorch 2.13.0+cu130 and a compatible CUDA driver. Install these versions from trusted package sources (the CUDA wheel may need the PyTorch CUDA 13.0 index). Verify the environment and snapshot before starting a server:

    python -B inference/qwen_runtime.py --snapshot "$SNAPSHOT"

Serve on localhost only. The requested settings use temperature 0, top_p 1, seed 0, and thinking disabled.

    hf download Qwen/Qwen3.5-27B --revision 5b7fa443bfe9ce691e9e3309eaef4355f251820d
    vllm serve "$SNAPSHOT" --tokenizer "$SNAPSHOT" --served-model-name Qwen/Qwen3.5-27B --dtype bfloat16 --tensor-parallel-size 1 --host 127.0.0.1 --port 8080 --max-model-len 8192 --max-num-seqs 1 --max-num-batched-tokens 2048 --gpu-memory-utilization 0.90 --no-enable-prefix-caching --language-model-only --default-chat-template-kwargs '{"enable_thinking":false}'

Set SNAPSHOT to the verified local revision directory first. Set a provider-side rental stop and supply its actual ISO-8601 deadline with --deadline-utc. The local runner stops starting transport calls near the deadline; it cannot stop the rental or enforce GPU charges.

    python -B inference/runner.py --run qwen-repeat-1 --execute --confirm-billing --confirm-rental-stop --snapshot "$SNAPSHOT" --deadline-utc "$DEADLINE_UTC" --evidence-root ../new-replay --resume

Omit --resume for a fresh evidence root. Do not expose the local endpoint to the internet.

## Score a completed new run

    python -B scripts/robustness_score.py --run-report ../new-replay/openai-repeat-1.json

The same authority selection and reference labels are used. New runs are not expected to recreate identical model outputs. Malformed attempts, transport failures and dependencies remain visible. The published results are produced by offline replay of the released validated records.
