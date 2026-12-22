# RULER-style context stress — context_agent

- SUT: `nvidia` / `qwen/qwen4-35b-a3b` @ `https://integrate.api.nvidia.com/v1/chat/completions`
- num_ctx=32768 · fractions=[0.8, 0.875, 0.95] · tasks=['niah', 'variable_tracking', 'common_words_extraction'] · seeds/cell=4 · max_steps=8 · prompt=ruler

Scored: 36 · mean string_match_all: 0.9472 · exact rate: 0.8333

| task | n | mean score | exact rate |
|---|---:|---:|---:|
| common_words_extraction | 12 | 0.8583 | 0.5833 |
| niah | 12 | 1.0 | 1.0 |
| variable_tracking | 12 | 0.9833 | 0.9167 |

| fraction of num_ctx | n | mean score | exact rate |
|---|---:|---:|---:|
| 0.8 | 12 | 0.975 | 0.8333 |
| 0.875 | 12 | 0.9333 | 0.8333 |
| 0.95 | 12 | 0.9333 | 0.8333 |

| task × fraction | n | mean score | exact rate |
|---|---:|---:|---:|
| common_words_extraction@0.8 | 4 | 0.975 | 0.75 |
| common_words_extraction@0.875 | 4 | 0.8 | 0.5 |
| common_words_extraction@0.95 | 4 | 0.8 | 0.5 |
| niah@0.8 | 4 | 1.0 | 1.0 |
| niah@0.875 | 4 | 1.0 | 1.0 |
| niah@0.95 | 4 | 1.0 | 1.0 |
| variable_tracking@0.8 | 4 | 0.95 | 0.75 |
| variable_tracking@0.875 | 4 | 1.0 | 1.0 |
| variable_tracking@0.95 | 4 | 1.0 | 1.0 |

- infra failures: 0 · errors: {}
