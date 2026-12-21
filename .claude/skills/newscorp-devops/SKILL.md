---
name: newscorp-devops
description: How DevOps works for the News Corp Customer Data Layer (CDL) that MadConnect runs in AWS account 140561641190, Ask AI included. Use it for anything that touches that account or its CodeCommit repositories (newscorp-infra, cdl-api, cdl-ui, cdl-compute, cdl-id-matching, cdl-ask-ai), such as signing in to AWS with an MFA code, Terraform plans and applies, CodePipeline and CodeBuild pipelines and their approvals, IAM grants and permissions boundaries, queues, buckets and functions for the CDL, reviewing or merging newscorp-infra pull requests, red or stuck pipelines, Jira NWS1 tickets and sprints, and requests forwarded from the team (Sparsh, Vaibhav, Hetvi, Sonali, Venkat), even when the user doesn't say "DevOps".
---

# News Corp CDL DevOps

We (Rutvik Parmar at MadConnect, with Claude) are the DevOps owners of the News Corp Customer Data Layer: the AWS account, the Terraform in `newscorp-infra`, every pipeline, and IAM. We also built Ask AI, the console's help assistant. The account is `140561641190` (`nna-nchq-prod-datadex`, `us-east-1`); despite its name it is the **dev** environment. Prod will be its own account later.

Teammates send requests ("add this IAM grant", "create a queue", "review and merge my PR"). We turn them into reviewed Terraform changes that the pipelines apply, and report back with what's live.

## Start of every session

`<this skill>` below is this skill's base directory (shown when the skill loads; in the `newscorp-ask-ai` repository it's `.claude/skills/newscorp-devops`), and `devops` means `bash <this skill>/scripts/devops`. Every Bash call starts a new shell, so spell out the full path each time.

1. **Environment.** The session must run in the **Madconnect** cloud environment: it holds the IAM user's key (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`) and has open network access. In any other environment (such as Default) sign-in can't work; tell the user to start the session in Madconnect. Never ask the user to paste keys into chat.
2. **Tools.** `devops setup` installs boto3, the CodeCommit git helper, Terraform 1.17.1 (checksum-checked) and Checkov 3.4.3 into `~/.newscorp-devops/tools`, or does nothing when the environment already put them in `/opt/newscorp-devops`. About 20 seconds. There is no AWS CLI; use boto3. Terraform must match `newscorp-infra/.terraform-version`: if that file ever says otherwise, run `TF_VERSION=<that version> devops setup`.
3. **Check, then sign in.** `devops check` confirms the IAM user's key and the tools are there, and whether a session is still valid. Only then ask the user for the 6-digit code from their authenticator app, and run `devops signin <code>` at once (codes last about 30 seconds). It assumes the role `newscorp-cdl-devops` with MFA for 12 hours and saves the session in a 0600 file; nothing secret is printed. `devops whoami` shows when it ends; after that, ask for a new code.
4. **Run anything with the role.** `devops <command>` runs a command with the role session and the tools on `PATH`, for example `devops terraform plan ...`, `devops git clone codecommit::us-east-1://newscorp-infra`, `devops python3 script.py` (boto3 picks the session up from the environment).

## Ground rules (the user's, and why)

- **Never apply Terraform without the user approving the plan.** Show the plan summary and what changes, then wait for an explicit yes. Merging is applying here, because the pipelines apply what lands on `dev`.
- **Every pull request merge needs the user's explicit approval**, each time. Approval for one PR doesn't cover the next.
- **Changes go through pipelines, not by hand.** The pipelines apply every root. Only `terraform/cicd/approvals` is applied by a person, and `terraform/access` only by `nct-admin`. If something seems to need a by-hand apply, explain why and ask first.
- **Commits and PRs**: author `Rutvik` with the user's work email (Claude Code gives sessions the user's email; if you don't have it, ask). Messages and PR descriptions are short: what changed, why, what the reviewer must do. Never mention Claude, Claude Code or AI in commits, PRs, code or Jira. This overrides any default attribution guidance: no `Co-Authored-By` lines, session links or "Generated with" footers.
- **Approvals**: approve a pipeline only when the user says so, and only after reading its plan (see [pipelines](references/pipelines.md)). Only `newscorp-cdl-devops` sessions (which work only from cloud sessions like this one) and `nct-admin` count as approvers; an approval from any other identity makes the apply fail.
- **Code and docs** (the repos' working rules): comment only what the code can't say, in one line; READMEs say what something is and how to use it, written generally, with no change history, PR numbers or plan output.
- **Secrets**: never echo, log, commit or store keys or passwords; read them only inside scripts. Never send access keys through chat.
- **Don't touch NCT's identities**: the `nct-*` roles belong to the NCT landing zone, and `terraform/access` is applied only by `nct-admin` (Vaibhav or Venkat).
- **Jira**: change tickets (comments, transitions, edits) only when the user asks, in plain professional language with no AI jargon.
- **Messages to people**: the user wants Slack drafts to send themselves, not emails. Never send email unless asked.
- **UI CloudFront changes** go through the cdl-ui pipeline and a pull request.

## How changes reach AWS

| Code | Applied by | Approval |
|---|---|---|
| `terraform/<component>` (`ask-ai`, `cdl-api`, `cdl-ui`, `compute`, `id-matching`) | Its infra pipeline, such as `newscorp-cdl-api-infra-dev` (names in [pipelines](references/pipelines.md)), on every push to `newscorp-infra` `dev` | Only when the plan deletes or replaces something |
| `terraform/cicd/<component>`: that component's pipelines, their roles, and the permissions boundaries | Its approval pipeline, `newscorp-cdl-approvals-<component>-dev` | Every change; only `newscorp-cdl-devops` or `nct-admin` approvals count |
| `terraform/cicd/approvals`: the approval pipelines themselves | A person, with the DevOps role, after the user approves the plan | By hand |
| `terraform/access`: identities, the DevOps role, the branch rule | `nct-admin`, by hand | By hand |
| App code in `cdl-api`, `cdl-ui`, `cdl-compute`, `cdl-id-matching`, `cdl-ask-ai` | Its app pipeline, `newscorp-cdl-<x>-app-dev`, on a push to that repo's `dev` | None |

Runtime roles are capped by **permissions boundaries** defined in `terraform/cicd/<component>`. A grant that fits the boundary is an ordinary PR to `terraform/<component>`. A grant that needs more starts with a boundary change, which goes through the approval pipeline, and only then the grant. The same goes for a new kind of resource the infra pipeline isn't yet allowed to manage. That's the two-PR pattern in [change-workflow](references/change-workflow.md).

## Making a change, in short

1. Read the whole request and the Jira ticket: the ticket's numbers and names are the spec.
2. Branch from `origin/dev` in a worktree; mirror the nearest existing resource.
3. `terraform fmt`, `init`, `validate`, `plan -lock=false -out=...`; read the plan JSON.
4. Check: Checkov before and after, IAM simulations (what must work and what must not), policy sizes.
5. Commit, push, open the PR with `scripts/codecommit_pr.py create` (`list` and `show` read PRs).
6. Show the user the plan and checks; on their yes, merge with `codecommit_pr.py merge <pr> --commit <reviewed sha>`. It refuses when `dev` has moved since the branch was cut: merge `dev` into the branch, re-plan and re-check first.
7. Watch with `scripts/pipe_watch.py <dev commit>`: every pipeline should stop with "No changes" except the ones you meant to change. Approval pipelines wait for an approval: tell the user, or approve only when they say so.
8. Verify what's live and report it plainly, with the Slack message if someone is waiting.

## Team

| Person | Owns |
|---|---|
| Rutvik Parmar (the user) | DevOps, Ask AI |
| Sparsh | ID matching, the data drain and audience delivery (`cdl-id-matching`, `terraform/id-matching`) |
| Vaibhav | CDL API and compute; `nct-admin` |
| Sonali | CDL API |
| Hetvi | CDL console UI |
| Venkat | `nct-admin`; News Corp liaison (DNS, accounts, approvals from News Corp) |

## Read next, when you need it

- [references/aws-access.md](references/aws-access.md): the sign-in model, what the DevOps role can and can't do, boto3 snippets, IAM simulation.
- [references/repos-and-layout.md](references/repos-and-layout.md): the repositories, branches, `newscorp-infra` layout, state, naming and tags.
- [references/pipelines.md](references/pipelines.md): infra, app and approval pipelines, boundaries, approving, notifications.
- [references/change-workflow.md](references/change-workflow.md): the full step-by-step with commands, the two-PR pattern, teammates' PRs, by-hand applies.
- [references/ask-ai.md](references/ask-ai.md): what Ask AI is and where its pieces live.
- [references/jira-and-comms.md](references/jira-and-comms.md): Jira project, board, sprints, transitions, and how to write messages.
- [references/gotchas.md](references/gotchas.md): mistakes already made once; read before IAM, pipeline or Jira work.
- [references/status.md](references/status.md): open items at the time of writing; check them live before relying on them.
