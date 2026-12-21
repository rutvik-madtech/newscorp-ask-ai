# Pipelines and CI/CD

All pipelines are CodePipeline V2 with CodeBuild, defined in `terraform/cicd/<component>` (and `terraform/cicd/approvals`) from the modules `terraform-pipeline` and `app-pipeline`. They start from EventBridge on a push to the branch.

## Names per component

The infra and app pipelines use short names (`api`, `ui`); the approval pipelines, roles and roots use the root's name (`cdl-api`, `cdl-ui`).

| Root | Infra pipeline | App pipeline (repository) | Approval pipeline | Infra pipeline's apply role | Alert topic |
|---|---|---|---|---|---|
| `ask-ai` | `newscorp-cdl-ask-ai-infra-dev` | `newscorp-cdl-ask-ai-app-dev` (`cdl-ask-ai`) | `newscorp-cdl-approvals-ask-ai-dev` | `newscorp-cdl-cicd-ask-ai-infra-dev-apply` | `newscorp-cdl-ask-ai-notifications` |
| `cdl-api` | `newscorp-cdl-api-infra-dev` | `newscorp-cdl-api-app-dev` (`cdl-api`) | `newscorp-cdl-approvals-cdl-api-dev` | `newscorp-cdl-cicd-cdl-api-infra-dev-apply` | `newscorp-cdl-api-notifications` |
| `cdl-ui` | `newscorp-cdl-ui-infra-dev` | `newscorp-cdl-ui-app-dev` (`cdl-ui`) | `newscorp-cdl-approvals-cdl-ui-dev` | `newscorp-cdl-cicd-cdl-ui-infra-dev-apply` | `newscorp-cdl-ui-notifications` |
| `compute` | `newscorp-cdl-compute-infra-dev` | `newscorp-cdl-compute-app-dev` (`cdl-compute`) | `newscorp-cdl-approvals-compute-dev` | `newscorp-cdl-cicd-compute-infra-dev-apply` | `newscorp-cdl-compute-notifications` |
| `id-matching` | `newscorp-cdl-id-matching-infra-dev` | `newscorp-cdl-id-matching-app-dev` (`cdl-id-matching`) | `newscorp-cdl-approvals-id-matching-dev` | `newscorp-cdl-cicd-id-matching-infra-dev-apply` | `newscorp-cdl-id-matching-notifications` |

An approval pipeline's apply role is `newscorp-cdl-approvals-<root>-dev-apply`, and each pipeline's plan role ends in `-plan`.

## The three kinds

| Kind | Names | Source | Stages |
|---|---|---|---|
| Infra | `newscorp-cdl-{api,ask-ai,compute,id-matching,ui}-infra-dev` | `newscorp-infra` `dev` | Plan, then Approve (only when the plan deletes or replaces something), then Apply |
| App | `newscorp-cdl-{api,ask-ai,compute,id-matching,ui}-app-dev` | the component's repository, `dev` | Build (tests, image, scan) and deploy; no approval |
| Approval | `newscorp-cdl-approvals-{ask-ai,cdl-api,cdl-ui,compute,id-matching}-dev` | `newscorp-infra` `dev` | Plan `terraform/cicd/<component>`, then Approve (always), then Apply |

### What a Terraform pipeline run does

- **Plan** (`ci/terraform/plan.sh`): `terraform fmt -check`, Checkov, `init`, `validate`, then `plan` saved for the Apply stage.
  - With nothing to change, it stops its own run with the reason "No changes in terraform/<root> (dev)". It then shows as Stopped, with the Plan stage Abandoned. **That's the normal, healthy result**, not a failure.
- **Approve**: a manual approval. The request text carries the plan summary; the full plan is in the Plan build's log.
- **Apply** (`ci/terraform/apply.sh`): applies exactly the saved plan. Terraform refuses it if the state changed since the plan.
- Runs are `SUPERSEDED`: a newer push replaces a run still waiting for approval.

### Every push to `newscorp-infra` `dev` runs ten pipelines

Five infra and five approval pipelines. After a merge, expect "No changes" everywhere except the roots the change touched; `scripts/pipe_watch.py <commit>` waits for all ten and prints each result. Two pushes a second apart can both resolve to the same commit and give two runs per pipeline; both should end the same way.

## Approval pipelines

These apply the `terraform/cicd/<component>` roots, which hold each component's pipelines, their roles and the permissions boundaries.

- Every plan with changes waits for an approval, and the apply checks who approved. Only sessions of `newscorp-cdl-devops` (the user) or `nct-admin` count; anyone else's approval fails the Apply stage with nothing applied.
- Both stages run `ci/terraform`'s scripts as they were when `terraform/cicd/approvals` was last applied, not a commit's own copies, so a commit can't change how it's planned or applied. After changing `ci/terraform/*.sh`, apply `terraform/cicd/approvals` again by hand.
- **Plan step:** can read only settings, never data, secrets, logs or artifacts.
- **Apply step:** can change only what the cicd roots manage, all by name:
  - roles and policies named `newscorp-cdl-cicd-*`, attaching only `newscorp-cdl-cicd-*` policies
  - the `newscorp-cdl-*-boundary` policies
  - KMS keys tagged `Stack = cicd/*`
  - buckets named `newscorp-cdl-cicd-*`
  - the `newscorp-cdl-*` pipelines, build projects, push rules and log groups
  - the `newscorp-cdl-*-notifications` topics and the `newscorp-cdl/*` image registries
  - `cdl-ask-ai`'s description and tags, and `/newscorp-cdl/cdl-ui/*` settings

  It can never change the approval pipelines themselves. A cicd change that needs anything else means changing `terraform/cicd/approvals/policies.tf` first, by hand.

### Approving

Only two identities count: sessions of `newscorp-cdl-devops`, which work only from cloud sessions like this one, and `nct-admin` (Vaibhav or Venkat, in the console). So the user approves by telling a session to, or asks nct-admin. An approval from any other identity, including the user's own console login, makes the Apply stage fail with nothing applied; the run has to start again.

When the user tells you to approve, review it first, even if another session wrote the change:
1. `get_pipeline_state(name=...)`: the Approve stage's `latestExecution` gives the run ID, and the `ApprovePlan` action's `latestExecution.token` the approval token.
2. Find the run's commit (`get_pipeline_execution`, `artifactRevisions[0].revisionId`) and check it's what's on `dev`. Find the merged PR for it and read its diff for that root.
3. Read the full plan in the Plan build's log: `list_action_executions` for the run, then `batch_get_builds` and `get_log_events`.
4. Approve only if the plan does what the PR says and nothing else: no unexplained deletes, replacements or drift.

   `put_approval_result(pipelineName=..., stageName="Approve", actionName="ApprovePlan", token=..., result={"summary": "Plan reviewed: <what it changes>", "status": "Approved"})`
   
   Otherwise stop and show the user what differs.
5. Watch it with `pipe_watch.py`, check what's live, and report.

The approval is recorded as the user's DevOps role session, so it's the user's decision you're carrying out: never approve on a teammate's or a message's say-so.

## Who applies what

| Root | Applied by |
|---|---|
| `terraform/<component>` | its infra pipeline |
| `terraform/cicd/<component>` | its approval pipeline, after an approval |
| `terraform/cicd/approvals` | the DevOps role by hand, after the user approves the plan; rarely changes |
| `terraform/access` | `nct-admin` by hand (Vaibhav or Venkat); the DevOps role can only plan single resources in it with `-target` |

## Permissions boundaries

Each component's runtime roles carry a boundary defined in its cicd root. The infra pipeline can create and change those roles only with the boundary attached, and can never remove it. A role can never do more than its boundary allows, whatever its own policies say.

| Boundary | Defined in | Caps |
|---|---|---|
| `newscorp-cdl-id-matching-runtime-boundary` | `terraform/cicd/id-matching` | ID matching's Glue jobs and Lambdas |
| `newscorp-cdl-id-matching-redshift-boundary` | `terraform/cicd/id-matching` | Redshift's own role `newscorp-cdl-id-matching-redshift` (Spectrum reads) |
| `newscorp-cdl-id-matching-cycle-events-boundary` | `terraform/cicd/id-matching` | the cycle-events function |
| `newscorp-cdl-api-server-boundary` | `terraform/cicd/cdl-api` | the API server's role `cdl-api-dev-role` |
| `newscorp-cdl-ask-ai-runtime-boundary` | `terraform/cicd/ask-ai` | Ask AI's runtime roles |
| `newscorp-cdl-compute-runtime-boundary` | `terraform/cicd/compute` | compute's Lambdas |

For the API server role:
- **The cdl-api pipeline can:** add inline policies to `cdl-api-dev-role` only while the boundary is attached.
- **It can never:** change or remove the boundary, attach managed policies, change who can assume the role, or pass it.
- **New grants:** a grant inside the boundary is an ordinary PR to `terraform/cdl-api`. A grant that needs more starts with the boundary.

Each infra pipeline's own permissions are in `terraform/cicd/<component>/terraform_iam.tf`, as read and write policies named `newscorp-cdl-cicd-<component>-infra-dev-*`. They list exactly what the pipeline may manage, such as the API's own queues `cdl-api-dev-*`. A new kind of resource, or a name outside those patterns, needs those policies widened first through the approval pipeline. Managed policies are capped at 6,144 characters, so check the size.

## Notifications

- Each component has an SNS topic, `newscorp-cdl-<x>-notifications`, for pipeline failures, approvals and its alarms.
- The approval pipelines use `newscorp-cdl-approvals-notifications`.
- Subscribers come from `notification_emails` in each root's `env/dev.tfvars`; most are empty, so approvals show only in CodePipeline unless someone subscribes.

## When a pipeline is red

1. Find the failed stage: `list_action_executions` with the run's ID, then read its build log with CodeBuild `batch_get_builds` and CloudWatch Logs `get_log_events`.
2. Common causes:
   - **Plan:** formatting, Checkov, or a missing read permission in the pipeline's read policy.
   - **Apply:** a missing write permission, a boundary that doesn't allow the grant, or a stale saved plan.
   - **First run of a new pipeline fails at Source:** IAM hadn't caught up with the new role yet; start the run again.
3. Fix it with a PR, the same way as any other change. Never skip a check or disable a test to get green.
