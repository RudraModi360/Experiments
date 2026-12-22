# RULER-style context stress — context_agent

- SUT: `nvidia` / `qwen/qwen4-35b-a3b` @ `https://integrate.api.nvidia.com/v1/chat/completions`
- num_ctx=32768 · fractions=[0.8, 0.875, 0.95] · tasks=['niah', 'variable_tracking', 'common_words_extraction'] · seeds/cell=2 · max_steps=8 · prompt=ruler

Scored: 18 · mean string_match_all: 0.9444 · exact rate: 0.8889

| task | n | mean score | exact rate |
|---|---:|---:|---:|
| common_words_extraction | 6 | 0.8333 | 0.6667 |
| niah | 6 | 1.0 | 1.0 |
| variable_tracking | 6 | 1.0 | 1.0 |

| fraction of num_ctx | n | mean score | exact rate |
|---|---:|---:|---:|
| 0.8 | 6 | 1.0 | 1.0 |
| 0.875 | 6 | 0.9167 | 0.8333 |
| 0.95 | 6 | 0.9167 | 0.8333 |

| task × fraction | n | mean score | exact rate |
|---|---:|---:|---:|
| common_words_extraction@0.8 | 2 | 1.0 | 1.0 |
| common_words_extraction@0.875 | 2 | 0.75 | 0.5 |
| common_words_extraction@0.95 | 2 | 0.75 | 0.5 |
| niah@0.8 | 2 | 1.0 | 1.0 |
| niah@0.875 | 2 | 1.0 | 1.0 |
| niah@0.95 | 2 | 1.0 | 1.0 |
| variable_tracking@0.8 | 2 | 1.0 | 1.0 |
| variable_tracking@0.875 | 2 | 1.0 | 1.0 |
| variable_tracking@0.95 | 2 | 1.0 | 1.0 |

- infra failures: 0 · errors: {}
