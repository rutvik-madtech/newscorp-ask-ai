# Repositories and layout

## Repositories

All code is in AWS CodeCommit (`us-east-1`) in account `140561641190`, reached with `devops git clone codecommit::us-east-1://<repo>` (the `git-remote-codecommit` helper uses the role session). GitHub isn't used for these.

| Repository | What | Pipeline |
|---|---|---|
| `newscorp-infra` | All Terraform: every component, its pipelines, access, modules, CI scripts | The infra and approval pipelines |
| `cdl-api` | The CDL API (runs in Docker on an EC2 instance behind CloudFront) | `newscorp-cdl-api-app-dev` |
| `cdl-ui` | The CDL console (static site on CloudFront) | `newscorp-cdl-ui-app-dev` |
| `cdl-compute` | Compute jobs: submit and collect Lambdas | `newscorp-cdl-compute-app-dev` |
| `cdl-id-matching` | ID matching: Glue jobs, Lambdas, the cycle workflow, Redshift SQL | `newscorp-cdl-id-matching-app-dev` |
| `cdl-ask-ai` | Ask AI: the Lambda image, help articles, evals | `newscorp-cdl-ask-ai-app-dev` |
| `cdl-ask-ai-agent-core` | Ask AI agent work | |
| `newscorp-infra-icl` | ICL's infrastructure; outside the DevOps role's reach | |

The GitHub repository `rutvik-madtech/newscorp-ask-ai` holds the Ask AI plan (`docs/ASK_AI_PLAN.md`), sample help articles (`kb-sample/`) and this skill.

## Branches

- `dev` is the only long-lived branch for now; `main` arrives with the prod account, as the release branch, taking only commits `dev` already deployed.
- `dev` and `main` change only through merged pull requests: direct pushes, commits, file edits, branch merges and deletes are denied by `newscorp-cdl-codecommit-pr-only`. It applies to the DevOps role, `datadex-cdl` and the UI developer user; the `nct-*` roles aren't covered.
- Any other branch can be pushed freely. Name branches after the change, such as `cdl-api-delivery-requests-queue`.
- A new repository's `dev` can't be created by a push: push the first commit to a working branch, then create `dev` from that commit with the CreateBranch API and make it the default branch.
- Pull request IDs are account-wide, not per repository.

## newscorp-infra

```
.terraform-version             the Terraform release every root and pipeline uses
Makefile                       make plan|apply STACK=<root> ENV=dev, make check (fmt, validate, Checkov)
ci/terraform/                  install-terraform.sh, plan.sh, apply.sh and the buildspecs every Terraform pipeline runs
docs/adr/                      decisions, starting with 0001 (repository structure)
terraform/
  access/                      identities, the DevOps user and role, the branch rule (nct-admin applies)
  ask-ai/ cdl-api/ cdl-ui/ compute/ id-matching/    one root per component (its infra pipeline applies)
  cicd/<component>/            that component's pipelines, their roles and policies, its boundaries, key, artifact bucket, alert topic
  cicd/approvals/              the approval pipelines for the cicd roots (a person applies)
  modules/                     terraform-pipeline, app-pipeline, zip-lambda, container-lambda, glue-spark-job,
                               private-rest-api, redshift-serverless, bedrock-knowledge-base, state-machine-workflow, service-naming
```

Every root has:
- `env/dev.tfvars` and `env/dev.backend.hcl` (prod files come with the prod account; some roots have `*.example` ones);
- a README saying what the root holds and who applies it. Keep it current when you change the root.

## State

- Bucket `newscorp-cdl-prod-terraform-state` (S3-managed encryption), one key per root, set in its `env/dev.backend.hcl`. `cicd/<component>/terraform.tfstate` is used for the cicd roots.
- Locking uses S3 lock files (`use_lockfile = true`). Plan with `-lock=false` when you only read; applies always lock.
- Each pipeline's roles can read and write only their own root's key.

## Key resources

| Resource | What to know |
|---|---|
| `newscorp-cdl-bu-data` | The business units' data and the cycle's working files, in `terraform/id-matching`: `bu-storage/<bu>/processed/` and `/suppression/`, `pipeline-work/cycle-work/` and `/audience/` (expire after days), `cycle-ledger/` (run records, `term_counts/`, `term_list.json`), `analysis/`. S3-managed encryption and no bucket policy, so access is decided by IAM alone |
| `cdl-api-dev-role` | The API server's role (EC2 instance profile), in `terraform/cdl-api`, capped by `newscorp-cdl-api-server-boundary` |
| `newscorp-cdl-id-matching-redshift` | Redshift Serverless's own role, used by Spectrum to read S3, capped by its own boundary |
| `newscorp-cdl-compute-requests` and `-results` | The compute queues, each with a DLQ |
| `cdl-api-dev-delivery-requests` | The API's delivery request queue (DLQ after 5 failed receives) |
| `newscorp-cdl-prod-terraform-state` | All Terraform state |

To find a role's name, read the root: `grep -n 'resource "aws_iam_role"' -A3 terraform/<root>/*.tf`. Or list them live: `iam.get_paginator("list_roles")` and filter on the `newscorp-cdl-<component>-` prefix. Its policies are in the same root, often next to the resource they're for.

## Naming and tags

| Thing | Pattern |
|---|---|
| API server resources | `cdl-api-dev-*` (role `cdl-api-dev-role`, queues, secrets, alarms `newscorp-cdl-api-*`) |
| Other components | `newscorp-cdl-<component>-*` |
| Pipelines | `newscorp-cdl-<x>-infra-dev`, `newscorp-cdl-<x>-app-dev`, `newscorp-cdl-approvals-<component>-dev` |
| Pipeline roles, keys, buckets | `newscorp-cdl-cicd-<component>-*`, `alias/newscorp-cdl-cicd-<component>` |
| Boundaries | `newscorp-cdl-<component>-*-boundary`, `newscorp-cdl-api-server-boundary` |

Providers set default tags on everything: `Project = newscorp-cdl`, `Environment`, `Stack` (the root's path, such as `cicd/cdl-api`), `Repository = newscorp-infra`, `ManagedBy = Terraform`. `Project` matters: the DevOps role is denied anything tagged with another project. The approval pipelines find the cicd roots' KMS keys by `Stack = cicd/*`.
