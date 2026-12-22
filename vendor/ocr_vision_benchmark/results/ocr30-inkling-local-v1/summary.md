# OCR capability — context_agent

- SUT: `llama-cpp` / `unsloth/Inkling-2-Mini-GGUF:UD-IQ3_XXS` @ `http://127.0.0.1:8000/v1`
- Sample: 30 · max_steps=15

Scored: 30 · accuracy: 0.8667 (26 correct) · DocVQA mean ANLS: 1.0

| source | n | correct | accuracy |
|---|---:|---:|---:|
| chartqa | 10 | 8 | 0.8 |
| docvqa | 10 | 10 | 1.0 |
| ocrbench | 10 | 8 | 0.8 |

- view_image used on 1.0 of tasks · vision_rejected tasks: 0
- errors: {'wrong_answer': 4}
