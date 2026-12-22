# RULER-style context stress — context_agent

- SUT: `nvidia` / `qwen/qwen4-35b-a3b` @ `https://integrate.api.nvidia.com/v1/chat/completions`
- num_ctx=32768 · fractions=[0.8, 0.875, 0.95] · tasks=['niah', 'variable_tracking', 'common_words_extraction'] · seeds/cell=2 · max_steps=8 · prompt=ruler

Scored: 1 · mean string_match_all: 1.0 · exact rate: 1.0

| task | n | mean score | exact rate |
|---|---:|---:|---:|
| niah | 1 | 1.0 | 1.0 |

| fraction of num_ctx | n | mean score | exact rate |
|---|---:|---:|---:|
| 0.8 | 1 | 1.0 | 1.0 |

| task × fraction | n | mean score | exact rate |
|---|---:|---:|---:|
| niah@0.8 | 1 | 1.0 | 1.0 |

- infra failures: 0 · errors: {}
