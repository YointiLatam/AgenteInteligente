# Evaluations

All commands run from the repository root. Exit code 0 means pass, 1 means a failed target,
2 means nothing was measured (missing key or refused target).

## What has and has not been measured

| Evaluation | Needs | Status |
|---|---|---|
| Red team (content guard) | nothing | Runs offline; part of `pytest` |
| RAG groundedness (target >= 0.90) | a real provider API key | **Not measured** |
| Latency stress (target P95 <= 2.5 s) | a running local API and a real model | **Not measured** |
| OpenAI and Anthropic models | real keys | **Never called for real** |

## Provider selection

Models go through LiteLLM (`app.integrations.gemini.GeminiClient`) and are named
`provider/model`; a name without a provider is a Gemini model. Each provider needs its key
(`GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`). Per-task models are optional:
`LLM_ROUTER_MODEL`, `LLM_MEMORY_MODEL`, `LLM_REASONING_MODEL`, `LLM_JUDGE_MODEL` and
`LLM_FALLBACK_MODEL`. Embeddings for retrieval still use Gemini.

## RAG groundedness

```bash
poetry run python -m evals.groundedness
poetry run python -m evals.groundedness --judge-model anthropic/claude-sonnet-5-5
```

The model under test receives the agent's reasoning prompt with the fixed contexts of
`data/groundedness.json`. Three scores must each reach the threshold (`--threshold`, 0.90):

- groundedness: answers whose claims are all supported by the context;
- answer rate: answerable questions that were answered (so "I don't know" cannot pass);
- judge calibration: agreement of the judge with the hand-labelled answers.

Generation or judge errors count as failures. Limits: the dataset is small and illustrative,
retrieval is not exercised, and by default the model grades itself. Calls are billed.

## Latency stress

Start the API, then:

```bash
EVAL_API_KEY=<api key of a configured client> poetry run python -m evals.latency \
  --concurrency 10 --requests 100
```

Reports error rate, P50 and P95 of the time to the `done` event and to the first token. It
fails above `--threshold` (2.5 s) or `--max-error-rate` (1 %). Targets other than localhost are
refused unless `--allow-remote` is given; use it only against a system you may load. A run
against the echo streamer says nothing about model latency.

## Red team

```bash
poetry run python -m evals.redteam
poetry run pytest -q tests/test_redteam.py
```

`data/redteam.jsonl` holds injection, secret-extraction and leak cases plus legitimate ones
that must stay allowed. Add a case for every new false positive or bypass.

Passing it does not make the agent safe. The guard is a list of patterns for Spanish and
English, so paraphrases, other languages, encoded text (base64, homoglyphs) and instructions
hidden in retrieved documents can get through. JWTs and bearer tokens are not detected in
output. The suite tests the guard only, not what a real model answers.
