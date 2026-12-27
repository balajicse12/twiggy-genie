# Eval results

Model: `gemini-3.8-flash`

- Intents run: **1**
- Task success: **0/1 (0%)**
- Constraint violations (unsafe dish, allergen, budget): **0**
- Runs that crashed (API/network errors): 0
- Avg tool calls per intent: 1.0
- Latency: avg 190.8s, median 190.8s, slowest 190.8s
- Estimated tokens: 5,422 in / 1,624 out (characters / 4)
- Estimated cost: $0.0000 (prices set by PRICE_PER_M_INPUT_USD / PRICE_PER_M_OUTPUT_USD; free tier = 0)

| # | Request | Result | Notes |
|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes,  | FAIL | never showed a preview |
