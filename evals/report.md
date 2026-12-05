# Match quality report

Generated 2026-12-04 22:37 UTC · judge: offline rubric (no API key) · embeddings: local
Golden set: 30 labelled engineer-role pairs, 6 engineers, 15 roles

| Metric | Value |
|---|---|
| precision@3 (labelled roles in top 3 that are good) | 0.92 |
| hit@3 (engineers with a good role in top 3) | 1.00 |
| judge agreement with labels (score >= 60 = good) | 1.00 (30/30) |
| judge confusion (TP / FP / FN / TN) | 9 / 0 / 0 / 21 |
| mean latency per judge call | 0 ms |
| mean latency per full match run | 4 ms |
| cost per match run | $0.0000 |
| live review labels (feedback.jsonl) | 0 |

## Top 3 per engineer

- **synthetic:platform**: quillmark-ai-founding-engineer-platform (good), lanternlearn-ai-engineer-learning-products (good), northpine-health-founding-engineer-specialty-medication-access (unlabelled)
- **synthetic:data**: tidewater-data-senior-software-engineer-data-platform (good), orbitline-senior-site-reliability-engineer (unlabelled), brightwell-pay-senior-backend-engineer-payments (unlabelled)
- **synthetic:ios**: mintbridge-founding-mobile-engineer-ios (good), ferrobyte-founding-engineer-small-business-agents (unlabelled), brightwell-pay-senior-backend-engineer-payments (unlabelled)
- **synthetic:ml**: kestrelworks-robotics-machine-learning-engineer-autonomy (good), ridgeway-freight-software-engineer-new-grad (unlabelled), orbitline-senior-site-reliability-engineer (bad)
- **synthetic:fullstack**: plumtree-commerce-frontend-engineer (good), cobaltloop-founding-full-stack-engineer (good), lanternlearn-ai-engineer-learning-products (unlabelled)
- **synthetic:payments**: brightwell-pay-senior-backend-engineer-payments (good), sablehaven-security-security-engineer-identity-platform (unlabelled), ferrobyte-founding-engineer-small-business-agents (unlabelled)

## Judge disagreements

- none
