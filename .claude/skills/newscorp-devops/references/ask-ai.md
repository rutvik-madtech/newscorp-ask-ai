# Ask AI

The help assistant in the CDL console. It answers questions about how the console works, its concepts and policies, from the product's help articles only: never from CDL data, row-level BU data or personal data. Answers are filtered by the user's role (tier) and business unit, cite their sources, and decline questions about live figures with a link to the right console page.

## Pieces

| Piece | Where |
|---|---|
| Knowledge Base | Bedrock Knowledge Base on S3 Vectors, indexed from the help articles; each article is tagged with the roles allowed to read it |
| Function | A Lambda from the ECR image `newscorp-cdl/ask-ai`, using Claude on Bedrock with Guardrails |
| API | A private API Gateway reached through its VPC endpoint. Calls must be SigV4-signed, and only `cdl-api-dev-role` (the CDL API server) is allowed: the console talks to the API, the API to Ask AI |
| Infrastructure | `terraform/ask-ai` (applied by `newscorp-cdl-ask-ai-infra-dev`) and `terraform/cicd/ask-ai` (its pipelines, the `cdl-ask-ai` repository, the image registry, the runtime boundary) |
| Code | `cdl-ask-ai`: `src/` (the function), `knowledge-base/` (articles), `evals/` (`cases.json` test questions, retrieval checks, smoke answers), `tests/`, `buildspecs/` |
| Plan and research | GitHub `rutvik-madtech/newscorp-ask-ai`: `docs/ASK_AI_PLAN.md`, sample articles in `kb-sample/` |

## Its app pipeline, `newscorp-cdl-ask-ai-app-dev`

1. **Build:** lint, unit tests, articles and the Knowledge Base bundle, then build, push and scan the image.
2. **PublishKnowledgeBase:** sync the articles, re-index if they changed, and check each role's results.
3. **Deploy:** point the function at the new image digest, publish a version, smoke-test it, then move the `live` alias.

## Models

- **Claude:** used through Bedrock inference profiles.
- **Amazon Ergo** (`amazon.ergo-1.0`): enabled in the account and called only through the `us.amazon.ergo-1.0` and `global.amazon.ergo-1.0` profiles.
  - It returns a reasoning block before the text, so give it enough `maxTokens`; a few hundred at least.
  - The DevOps role can invoke it, but Ask AI's Lambda role can't yet.

## Jira

| Ticket | What |
|---|---|
| NWS1-103 | Epic for the Bedrock copilot and MCP agent endpoints; MCP isn't started |
| NWS1-125 | The console's Ask AI |
| NWS1-239 | The golden and red-team question sets |
| NWS1-430 | Content and console follow-ups (Vaibhav) |
