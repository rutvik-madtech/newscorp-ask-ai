# Ask AI

Ask AI is a chat assistant that answers questions from your existing Amazon Bedrock
Knowledge Base. Answers cite their sources. Each chat keeps its history, users can
reopen past chats, and preferences carry over to new chats. It runs **Claude Sonnet
5.5** through Claude in Amazon Bedrock, on Amazon Bedrock AgentCore, with a React web
app.

It is built on the [Fullstack AgentCore Solution Template (FAST)](https://github.com/awslabs/fullstack-solution-template-for-agentcore)
v0.4.2. The design, data model and the path of one chat turn are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## What users get

- **Answers from the knowledge base**, with numbered citations and a source list (title,
  link or S3 URI, and the cited passage).
- **Conversations.** Follow-up questions use the earlier turns of the chat.
- **Chat history.** Past chats are listed by date. Users can reopen a chat and continue
  it, rename it or delete it. Each chat has its own link (`?chat=<id>`).
- **Memory across chats.** AgentCore Memory extracts facts, preferences and chat
  summaries in the background, and the agent uses them in later chats.
- **Live streaming.** The answer streams as it is written, with each knowledge base
  search and an optional reasoning summary. Stop ends an answer and keeps what was
  shown.
- **Private to each user.** Users sign in with Amazon Cognito, and each user sees only
  their own chats and memory.

## How it works

```
Browser: React app on Amplify Hosting
 ├─ sign in ─────────────────► Amazon Cognito
 ├─ ask, streamed reply ─────► AgentCore Runtime: patterns/anthropic-kb-agent
 │                               ├─ Claude Sonnet 5.5 (Claude in Amazon Bedrock)
 │                               ├─ your Bedrock Knowledge Base (Retrieve)
 │                               ├─ AgentCore Memory (chat turns, long-term memory)
 │                               └─ DynamoDB sessions table (chat list)
 └─ chat list and history ───► API Gateway ─► sessions Lambda ─► DynamoDB, AgentCore Memory
```

The browser holds no AWS credentials. It sends the user's Cognito token, and the
agent calls AWS with its runtime IAM role.

## Repository layout

| Path | Contents |
|---|---|
| `patterns/anthropic-kb-agent/` | The agent: Claude client with refusal fallback, knowledge base search tool, streaming tool loop, memory, chat titles |
| `infra-cdk/` | CDK app: Cognito, AgentCore Runtime and Memory, sessions table, API Gateway, Lambdas, Amplify Hosting. `config.yaml` is the file you edit |
| `infra-cdk/lambdas/sessions/` | Sessions API: list, read, rename and delete chats |
| `frontend/` | React app: chat, chat list, citations and sources |
| `scripts/deploy-frontend.py` | Builds the React app and publishes it to Amplify Hosting |
| `tests/unit/` | Python unit tests for the agent and the sessions Lambda |
| `docs/` | `ARCHITECTURE.md` describes Ask AI; the other guides come from FAST |

The other `patterns/` folders and the AgentCore Gateway come from FAST. Ask AI does
not use them. They are kept as a starting point for adding tools later.

## Before you deploy

1. **A Bedrock Knowledge Base** in the AWS account you deploy to. It can be in a
   different region from the stack.
2. **Model access.** In the Amazon Bedrock console, in the region you deploy to,
   enable Claude Sonnet 5.5. Also enable Claude Sonnet 5, which is the refusal
   fallback (see [Known limits](#known-limits)).
3. **Tools.** Node.js 20+, AWS CLI v2, AWS CDK CLI (`npm install -g aws-cdk`),
   Python 3.11+, and Docker or Finch running.
4. **Your own AWS credentials**, preferably short-lived: IAM Identity Center, or a
   role that requires MFA.

## Configure

Edit `infra-cdk/config.yaml`:

```yaml
stack_name_base: ask-ai
admin_user_email: you@example.com   # optional: Cognito emails this address a temporary password

knowledge_base:
  id: ABCDE12345     # required: Bedrock console > Knowledge Bases
  region: ""         # empty means the stack's region
  description: "HR policies and benefits for employees"   # tells Claude what the KB holds
```

Until `knowledge_base.id` is set, the deploy stops with `knowledge_base.id is required
for the anthropic-kb-agent pattern`. The remaining settings have working defaults:
the model and its fallback, effort, history length, chat expiry and long-term
memory. The comments in `config.yaml` and section 7 of
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explain them.

## Deploy

Run these commands on your own machine. First sign in, then check which account you
are in:

```bash
aws sso login --profile <your-profile>   # IAM Identity Center only
export AWS_PROFILE=<your-profile>
aws sts get-caller-identity              # confirm the account before deploying
```

If your profile assumes a role that requires MFA, export temporary credentials to
the shell so every tool uses them. The AWS CLI prompts for the MFA code:

```bash
eval "$(aws configure export-credentials --profile <your-profile> --format env)"
```

Deploy the back end, then the web app:

```bash
cd infra-cdk
npm install
cdk bootstrap   # once per account and region
cdk deploy
cd ..
python scripts/deploy-frontend.py
```

`deploy-frontend.py` prints the app URL at the end. If `admin_user_email` is set, sign
in with the temporary password Cognito emails to that address. Otherwise create a
user in the Cognito console, in the user pool named `<stack_name_base>-user-pool`.
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) covers more: prerequisites, VPC mode,
deploying through CodeBuild without local tools, updates and troubleshooting.

After deploying, run the checks in section 10 of
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md):

- an answer with sources
- a follow-up question
- reopening, renaming and deleting a chat
- a preference remembered in a new chat
- Stop during an answer
- a second user who cannot see the first user's chats

`cdk destroy` in `infra-cdk/` removes the stack. That deletes every user's chats and
memory. Your knowledge base is not part of the stack, so it is not affected.

## Develop and test

The tests make no AWS calls: Claude replies and AWS responses are stubbed. To be
sure nothing can reach an AWS account, run them in a shell that has no AWS
credentials, and `exit` it when you are done:

```bash
env -u AWS_PROFILE -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY -u AWS_SESSION_TOKEN \
  -u AWS_REGION -u AWS_DEFAULT_REGION AWS_CONFIG_FILE=/dev/null \
  AWS_SHARED_CREDENTIALS_FILE=/dev/null AWS_EC2_METADATA_DISABLED=true bash
```

Run each block below from the repository root.

Agent and sessions Lambda (Python):

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r patterns/anthropic-kb-agent/requirements.txt aws-lambda-powertools pytest ruff
python -m pytest tests/unit/test_kb_agent_units.py tests/unit/test_kb_agent_conversation.py \
  tests/unit/test_kb_agent_entrypoint.py tests/unit/test_sessions_lambda.py
ruff check patterns/anthropic-kb-agent infra-cdk/lambdas/sessions tests/unit
ruff format --check patterns/anthropic-kb-agent infra-cdk/lambdas/sessions tests/unit
```

Infrastructure (CDK). The assertion tests synthesize the whole stack without
credentials:

```bash
cd infra-cdk
npm ci
npx tsc --noEmit
npx jest
```

Frontend:

```bash
cd frontend
npm ci
npm test
npm run lint
npm run build
```

To run the web app on your machine against a deployed stack, see
[docs/LOCAL_DEVELOPMENT.md](docs/LOCAL_DEVELOPMENT.md).

## Known limits

- **Refusal fallback.** If Claude Sonnet 5.5 declines a request, the agent retries it
  on Claude Sonnet 5, and the answer is marked as coming from the fallback model. Set
  `model.refusal_fallback_id: ""` to turn this off.
- **Broad model permission.** The runtime role is granted
  `bedrock-mantle:CreateInference` on `*`. Scope it down once you have confirmed the
  resource ARN format.
- **Same account.** The knowledge base must be in the same AWS account as the stack.
- **No document downloads.** Sources stored in S3 show their URI and passage, not a
  download link.
- **Memory costs.** Long-term memory is billed by AgentCore Memory for each stored
  record and each retrieval (see `config.yaml`). Set
  `backend.use_long_term_memory: false` to turn it off.

## Security

This project is a starting point, not a production-ready solution. You are
responsible for deciding how the AWS Shared Responsibility Model applies to your use
and for adding the controls you need. Section 9 of
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) describes the security design: how users
are isolated, how prompt injection from documents is handled, and what is logged.

## License

Apache-2.0. Built on FAST by Amazon Web Services; see [NOTICE](NOTICE) and
[LICENSE](LICENSE).
