# UC-02 EV-POLICY-02 evaluation artifacts, 2026-11-29

Three online runs of the five EV-POLICY-02 cases produced 3/5, 2/5, and 0/1 passing. The full harness payloads and the complete Aperture request and response bodies are stored here because `evals/results/` is gitignored.

## Runs

| Directory | Run | Eval session header | Aperture session | Requests | Cases passed |
|---|---|---|---|---|---|
| `full-1` | Full run 1, 2026-11-29 23:44:18 UTC+07 | `eval-20261129_234418-82bad7` | `xsid_08f1f39897fcd854` | 5 | 3/5 |
| `full-2` | Full run 2, 2026-11-29 23:48:50 UTC+07 | `eval-20261129_234850-e0d48e` | `xsid_4e98df1f45817a6d` | 5 | 2/5 |
| `iv-01-probe` | `EV-POLICY-02-IV-01` probe, 2026-11-29 23:42:42 UTC+07 | `eval-20261129_234242-46bc7c` | `xsid_fec9b7f61418a570` | 1 | 0/1 |

## Files

- `summary.md`: harness summary for the run.
- `results.json`: complete suite payload, including every case row, metric, and dataset check.
- `traces.jsonl`: one JSON object per LLM request. Each object contains the capture ID, Aperture session ID, eval session header, the stored summary text, the raw request body, and the raw response body.
- `trace-index.md`: capture ID map for the JSONL line order.

## Provenance

- Dataset: `evals/uc02/cases.jsonl`, 109 cases, combined SHA-256 `1b397f2ffd1b68e942e6a33a7e130a82f6a8589b6e2bd9fb3470d68109089c1a`, frozen at `2026-11-29T19:55:28+07:00`.
- Model: `openai:vertex-maas/deepseek-ai/deepseek-v4.1-flash-1017-maas`.
- Command: `python -m evals.run --uc uc02 --only EV-POLICY-02 --tag <tag>`.
- The original harness output remains under `evals/results/`. The files here are committed copies.
- Request and response bodies were exported from the Aperture capture of each LLM call. The request bodies include the full system prompt, source set, and question; the response bodies include the complete completion and usage block.

The results and findings are summarized in `docs/UC02_IMPROVEMENT_UPDATE.md` under `2026-11-29: EV-POLICY-02 targeted evaluation`.