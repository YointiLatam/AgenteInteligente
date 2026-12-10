# Evaluations

All commands run from the repository root. Exit code 0 means pass, 1 means a failed target,
2 means nothing was measured (missing key or refused target).

## What has and has not been measured

| Evaluation | Needs | Status |
|---|---|---|
| Red team (content guard) | nothing | Runs offline; part of `pytest` |
| RAG groundedness (target >= 0.90) | a real provider API key | **Not measured** |
| Latency stress (target P95 <= 2.5 s) | a running local API and a real model | **Not measured** |
| OpenAI and Anthropic clients | real keys | Tested only against mocked HTTP; **never called for real** |

## Provider selection

`LLM_PROVIDER` is `gemini` (default), `openai` or `anthropic`; code obtains the client with
`app.llm.factory.build_llm_client()`.

| Variable | Default |
|---|---|
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | none |
| `OPENAI_MODEL`, `OPENAI_FALLBACK_MODEL` | `gpt-4o-mini`, `gpt-4o` |
| `ANTHROPIC_MODEL`, `ANTHROPIC_FALLBACK_MODEL` | `claude-opus-5-5`, `claude-sonnet-5-5` |
| `ANTHROPIC_REFUSAL_FALLBACK` | `true` (server-side re-run of a safety refusal, may bill another model) |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_OUTPUT_TOKENS` | `60`, `16000` |
| `LLM_FALLBACK_ENABLED` | `false` |
| `LLM_FALLBACK_INPUT_TOKEN_LIMIT`, `LLM_FALLBACK_MAX_OUTPUT_TOKENS` | `8000`, `2048` |

The model defaults are only defaults: check that your account can use them. Embeddings for
retrieval still use Gemini whatever `LLM_PROVIDER` says.

## RAG groundedness

```bash
poetry run python -m evals.groundedness
poetry run python -m evals.groundedness --judge-provider anthropic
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
