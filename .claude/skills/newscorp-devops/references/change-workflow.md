# Making a change, step by step

`devops` below means `bash <this skill>/scripts/devops`. Work in a scratch folder outside the repos you were given (the session's scratchpad is a good place).

## 0. Understand the request

- Read the whole message and the Jira ticket. The ticket's description is the spec: counts, names, retention and limits come from it, not from memory or the nearest similar resource. A DLQ was once set to 3 receives when the ticket said 5.
- Work out which roots change and who applies each (see [pipelines](pipelines.md)). If anything is ambiguous and changes the outcome, ask before building.

## 1. Get the code

```bash
devops git clone codecommit::us-east-1://newscorp-infra
cd newscorp-infra
git config user.name Rutvik
git config user.email <the user's work email, from the session context>
devops git fetch origin dev
git worktree add -b <branch-name> ../wt/<short-name> origin/dev   # one worktree per change
```

Push with `devops git push -u origin <branch-name>`. Never push to `dev` or `main` (it's denied anyway).

Check `cat .terraform-version` matches `devops terraform version`; if it doesn't, run `TF_VERSION=<version> devops setup` before planning, because state written by a different Terraform release can break the pipelines.

## 2. Write the change

- Mirror the nearest existing resource in the same root: naming, encryption, retention, tags, alarm style. For example, new queues follow `terraform/compute/sqs.tf` (SQS-managed encryption, DLQ, 4 days' retention, 14 days on the DLQ) unless the ticket says otherwise.
- Put a grant next to the resource it's for (an `aws_iam_role_policy` in the same file), as the cdl-api root does.
- Variables get a description and an entry in `env/dev.tfvars` (and the prod example, if the root has one).
- Update the root's README table when you add something a reader would look for.
- Comments: one line, only what the code can't say.

## 3. Plan

```bash
cd terraform/<root>
devops terraform fmt -check -recursive .
devops terraform init -input=false -reconfigure -backend-config=env/dev.backend.hcl
git checkout -- .terraform.lock.hcl          # init can rewrite it; keep the committed one
devops terraform validate
devops terraform plan -input=false -lock=false -no-color -var-file=env/dev.tfvars -out=/path/to/change.tfplan
devops terraform show -json /path/to/change.tfplan > /path/to/change.json
```

Read the JSON, not just the summary:
- **Every change:** check that each changed attribute is one you meant to change.
- **Policies:** compare statements before and after.
- **Lifecycle rules:** check that the existing rules are unchanged.
- **A `-/+` replacement:** stop and ask.

Values that depend on new resources show as "known after apply"; build the expected policy JSON yourself to simulate it.

## 4. Check

- **Checkov**: `devops checkov -d terraform/<root> --framework terraform --quiet --compact --skip-path .terraform` on your branch and on `origin/dev` (from `git archive origin/dev terraform/<root> terraform/modules | tar -x -C <dir>`). Failures must stay at 0.
- **IAM**: simulate both what must be allowed and what must stay denied, with the planned policy and boundary (see [aws-access](aws-access.md)). For a change a pipeline will apply, also simulate that pipeline's apply role:
  - `newscorp-cdl-cicd-<component>-infra-dev-apply` for an infra pipeline;
  - `newscorp-cdl-approvals-<component>-dev-apply` for an approval pipeline.
- **Sizes**: managed policies max 6,144 characters without whitespace; a role's inline policies max 10,240 together.
- **Order**: if the grant only works after a boundary or pipeline change, simulate it under today's live boundary to prove the order matters, then use the two-PR pattern below.

## 5. Commit, push, open the PR

```bash
git add -A terraform/<root> && git commit -m "<root>: <what changed>" -m "<why, and what the reviewer must do>"
devops git push -u origin <branch-name>
devops python3 <this skill>/scripts/codecommit_pr.py create --branch <branch-name> --title "<same as the commit subject>" --description-file /path/to/description.md
```

The description is short: what changed, why, the plan summary, and what the reviewer must do ("merge; the cdl-api pipeline applies it", or "merge, then approve the plan in newscorp-cdl-approvals-cdl-api-dev").

## 6. Ask, then merge

Tell the user what the PR does, the plan summary and the checks, and ask in one plain question whether to merge (and, if needed, apply). Wait for a yes. Then:

```bash
devops python3 <this skill>/scripts/codecommit_pr.py list                              # open PRs in newscorp-infra (--repo for others)
devops python3 <this skill>/scripts/codecommit_pr.py show <pr>                        # still at the reviewed commit? can it fast-forward?
devops python3 <this skill>/scripts/codecommit_pr.py merge <pr> --commit <reviewed-sha>
```

The merge fast-forwards `dev` to the reviewed commit. If `dev` has moved since the branch was cut, it refuses, because the merged result isn't what you planned:
1. Merge `origin/dev` into the branch (never rebase a branch others use) and push.
2. Re-plan, re-check and tell the user if anything changed.
3. Merge again.

`--merge-commit` makes a `Merge PR <n>: <title>` commit instead. Use it only when the user accepts merging without re-planning, such as when `dev` moved only in other roots.

## 7. Watch and verify

```bash
devops python3 <this skill>/scripts/pipe_watch.py <new dev commit>
```

- Every pipeline you didn't mean to change should say "No changes".
- An approval pipeline will say "Waiting for approval". Tell the user, or approve only when they say so (see [pipelines](pipelines.md)).
- Then check what's live: describe the resource, simulate the live role, look at the logs. Report it plainly, with a Slack draft for whoever asked.

## The two-PR pattern

Use it when the app root's change needs something only a cicd root can give: a new kind of resource the infra pipeline isn't allowed to manage, or a grant wider than the boundary.

1. **PR A** in `terraform/cicd/<component>`: widen the pipeline's read and write policies and/or the boundary. Merge it, and the approval pipeline plans and waits; once approved, it applies.
2. **PR B** in `terraform/<component>`: the resource and the grant. Merge it only after PR A is applied; the infra pipeline applies it.

If you merge PR B first, the infra pipeline's apply fails on permissions, or the grant exists but does nothing.

## Teammates' pull requests

- Review them like your own: read the diff, plan their branch, run Checkov, simulate any IAM.
- Check that the infra pipeline's apply role may make every change (`simulate_principal_policy` on the pipeline's apply role).
- Report findings to the user. Push to a teammate's branch only when the user says so, and only by adding a commit; never rebase or force-push someone else's branch. Suggest a Slack message so they pull first.

## By-hand applies

Only `terraform/cicd/approvals`, or anything else the user explicitly approves, gets applied by hand:

1. Plan to a file and show the user the plan.
2. On their yes, apply that saved plan: `devops terraform apply -input=false <plan file>`. Applies always lock.
3. Verify what's live.
4. Merge the PR, so every pipeline plans "No changes" afterwards.

If an apply half-fails:
- Re-plan: the new plan should contain only the missing part.
- Make sure nothing else changed, then apply it; with concurrency problems, use `-parallelism=1`.
- Tell the user what happened.
