# JSONSchemaBench — context_agent

- SUT: `nvidia` / `nvidia/nemotron-3.5-lightning-30b-a3b` @ `https://integrate.api.nvidia.com/v1`
- Mode: `tool` · prompt: `discipline` · max_steps=1 · num_ctx=32768

Scored 20/20 schemas.
- **Schema-valid rate:** 0.750
- **Parse failures:** 0.25
- **Unknown tool rate:** 0.0
- **Step-limit rate:** 0.9
- **Tokens:** 62165

| config | n | valid | rate |
|---|---:|---:|---:|
| Github_easy | 7 | 5 | 0.7143 |
| Github_trivial | 7 | 6 | 0.8571 |
| Glaiveai2K | 6 | 4 | 0.6667 |

Error types:

- no_instance: 3
- oneOf: 1
- type: 1
