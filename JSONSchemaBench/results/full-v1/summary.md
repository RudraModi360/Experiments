# JSONSchemaBench — context_agent

- SUT: `nvidia` / `nvidia/nemotron-3.5-lightning-30b-a3b` @ `https://integrate.api.nvidia.com/v1`
- Mode: `tool` · prompt: `as-is` · max_steps=1 · num_ctx=32768

Scored 1224/1224 schemas.
- **Schema-valid rate:** 0.904
- **Parse failures:** 0.0016
- **Unknown tool rate:** 0.009
- **Step-limit rate:** 0.9951
- **Tokens:** 2614031

| config | n | valid | rate |
|---|---:|---:|---:|
| Github_easy | 577 | 489 | 0.8475 |
| Github_trivial | 134 | 118 | 0.8806 |
| Glaiveai2K | 513 | 500 | 0.9747 |

Error types:

- type: 71
- required: 21
- oneOf: 13
- additionalProperties: 3
- enum: 2
- no_instance: 2
- pattern: 2
- minItems: 1
- minProperties: 1
- anyOf: 1
