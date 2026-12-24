# Golden-Path FinOps Copilot

A self-service provisioning copilot that sits on the seam of platform
engineering and FinOps. A developer describes a resource in plain language; the
copilot turns it into a **right-sized, budget-checked, policy-gated pull
request**, never a direct apply.

The LLM (Claude on Amazon Bedrock) is a translation and advisory layer only. It
maps fuzzy intent onto a fixed catalog of vetted Terraform modules and argues
the cheapest option that still fits the workload. Every deterministic decision
(module selection, cost, budget, policy) lives in code, and the output is always
a diff a human reviews before anything is created.

## Architecture

![Golden-Path FinOps Copilot architecture: a developer request drives Claude on Amazon Bedrock, which calls deterministic right-sizing, cost, budget, and OPA/Rego tools to open a reviewed pull request; Terraform applies only on a human merge, provisioning the AWS resources on the right.](docs/architecture.png)

Claude on Bedrock is advisory and sits outside the determinism boundary.
Everything that actually decides lives in the "decisions in code" cluster, and
the only output is a reviewed pull request. Terraform applies solely on a human
merge, which is when the AWS resources on the right come into being. Regenerate
with `pip install diagrams` (needs Graphviz) and `python3 docs/architecture.py`.

## The flow

```
"I need a Postgres for staging, ~50GB, bursty, not latency critical"
        │
        ▼
  ┌───────────────┐   the model calls tools; it never writes Terraform
  │ Bedrock loop  │   list_golden_paths → right_size → estimate_cost → check_budget
  └──────┬────────┘
         ▼
  right-size   →  t4g burstable Graviton, gp3, nightly auto-stop  (cheapest that fits)
  estimate     →  ~$X/mo   (Infracost if installed, static price table otherwise)
  budget       →  ok / warn / over   vs the team's Cost Explorer envelope
  policy gate  →  OPA/Rego: tags, encryption, GPU approval, prod hardening
         ▼
  render       →  tfvars + module call + PR body  →  Pull Request (not apply)
```

## Closing the loop: waste reclamation

Provisioning is the *inform-and-prevent* half. The other half is acting on spend
that already exists. The cost intelligence dashboard *detects* idle spend
(unattached EBS, gp2 volumes, stray Elastic IPs); this copilot *acts* on it
through the same determinism boundary, via `list_waste_findings` and
`remediate_waste` (or `make reclaim` offline). Findings come from a local fixture
or, with `--source <dashboard>/waste`, straight from the live dashboard endpoint.

The output is a cleanup pull request with a reviewable script, never an apply,
held behind two deterministic gates:

- **Unattributed waste is never auto-remediated.** A finding with no `CostCenter`
  tag is listed but held, so a human decides. Same tagging discipline the
  guardrails enforce at provision time, applied here at the point of action.
- **Destructive actions need an approval label.** Deleting a volume or releasing
  an address waits for approval; the safe, reversible action (gp2 → gp3) ships
  immediately. The model surfaces what is held and why, and never sets the
  approval label itself.

That connects two repos into one lifecycle: the dashboard says *what* is being
wasted, and the copilot opens the reviewed PR that reclaims it.

## Requests for idp-platform (`copilot/idp`)

For [idp-platform](https://github.com/jordann6/idp-platform) the copilot writes no Terraform. The adapter turns a request into a pull request with one claim and its catalog entry, and the platform does the rest on AWS, Azure or GCP. Claude runs on Bedrock for all three, because it only fills in a short form. The team comes from your GitHub sign-in and the platform catalog, the cloud comes from the team, and every claim must pass the platform's own `scripts/validate-claim` first.

```bash
export IDP_PLATFORM_DIR=~/projects/idp-platform   # current main, with node, npm, kyverno and crossplane installed
gh auth login
python -m copilot.idp "a small database called orders" --team team-data
python -m copilot.idp "status of orders-api" --team team-data
```

The first command shows the cost and writes the files to `out/idp` without contacting the platform repository. Add `--open-pr` to be asked whether to open the pull request, which the copilot's own GitHub App then does. The design is in [ADR-0001](docs/adr/0001-idp-adapter.md).

### Known gaps of the Terraform flow

Everything outside `copilot/idp` is the original demonstration. It still works as before and has these gaps, which the adapter does not share.

- The web page has no sign-in, so anyone who can reach it can ask as any team.
- The team and the approval flag are accepted from the caller, and the model can set both in its tool call.
- The model can choose the address that waste findings are read from.
- When OPA is missing or fails, a Python copy of the policy decides instead.

## Why it holds up

The obvious question is "why an LLM instead of a Backstage form?" The form is
still there underneath, as the module catalog and the tool schemas. The model
just removes the requirement that the developer already knows which of N modules
and which instance family they need. Determinism stays in the modules and the
policy; the model's output is always reviewable as a diff. On Bedrock the model
call authenticates with IAM (SigV4), so there is no API key to store or leak,
which is itself on-brand for a FinOps/guardrails project.

## What broke along the way

1. **A GPU request was silently provisioned as a storage bucket.** The offline
   classifier keyed on the first matching keyword, so "gpu training box, 2TB
   storage" became an S3 bucket and never reached the GPU approval rule. That
   rule was unreachable from the offline path entirely. GPU intent is now
   detected first, right-sized to a `g5.xlarge`, kept off Spot so an
   interruption cannot kill a training job, and the flag is threaded through
   the Bedrock tool schema so both paths gate the same way.
2. **"2tb" quietly became 20 GB.** The size parser required a word boundary
   before the unit, and "2tb" has none, so every terabyte request fell back to
   the default. The parser now matches the digits directly against `tb`, `tib`
   and `terabytes`.
3. **The preview Bedrock client rejected newer models.** The Mantle preview
   client only recognized one generation of model ids. The copilot moved to the
   standard `AnthropicBedrock` client with a cross-region inference profile, and
   the model id guard now accepts region-prefixed profile ids.

The first two are the reason the deterministic half has unit tests: both
failures produced a plausible, wrong pull request rather than an error.

## Run it

```bash
make install

# Deterministic pipeline, no Bedrock call, works in CI with no AWS creds:
make demo
make demo REQ="production postgres, 300GB, low latency" TEAM=data-eng

# Close the loop: turn cost-dashboard waste findings into a cleanup PR:
make reclaim

# The real Bedrock tool-use loop (needs AWS creds + Bedrock model access):
make online

# Chat UI at http://127.0.0.1:8000
make web

# Unit tests + OPA policy tests:
make test
```

More examples: [`examples/requests.md`](examples/requests.md).

## Layout

| Path | What |
|------|------|
| `copilot/agent.py` | Bedrock tool-use loop (`AnthropicBedrock`) |
| `copilot/tools.py` | Tool schemas the model calls + dispatch |
| `copilot/catalog.py` | Golden-path catalog + the right-sizing engine |
| `copilot/cost.py` | Cost estimate (Infracost if present, else static table) |
| `copilot/budget.py` | Budget gate vs `data/cost-centers.yaml` |
| `copilot/render.py` | Policy gate + tfvars/PR rendering |
| `modules/` | Vetted Terraform modules (rds, ecs-service, s3-bucket, ec2, image-builder) |
| `policy/provision.rego` | OPA policy + fireable fixtures (`provision_test.rego`) |
| `web/` | FastAPI chat surface |
| `copilot/idp/` | Adapter that proposes idp-platform claims |
| `data/idp-prices.yaml` | Prices behind the adapter's cost estimate, with source and date |

## FinOps rules the right-sizer encodes

- Graviton (`t4g`/`m7g`) over x86 at equal specs
- Burstable for bursty, non-latency-critical workloads
- Fargate Spot for non-prod stateless services
- Nightly auto-stop for non-prod
- gp3 over gp2, KMS encryption always on
- Prod gets Multi-AZ, deletion protection, min capacity 2; never auto-stop
- Region-aware cost: estimates scale by a per-region multiplier (`data/prices.yaml`), so `eu-central-1` reads ~10% over `us-east-1`

## Hardened compute golden path (`kind: compute`)

Asking for an EC2 host ("a hardened EC2 bastion for staging in eu-central-1
behind Palo Alto") maps to `modules/ec2`, and the copilot enforces a fixed
posture: **CIS-hardened AMI** baked by the in-repo EC2 Image Builder pipeline
(`modules/image-builder`), **IMDSv2 required**, **no public IP** (private subnet
+ SSM Session Manager, no inbound SSH), encrypted gp3 root, and **all egress
routed through the shared Palo Alto VM-Series firewall** for inspection. Those
are not knobs the requester can turn off: the OPA gate re-checks every one of
them, so a hand-edited request that flips on a public IP or a soft AMI is denied
(see the `compute` fixtures in `provision_test.rego`).

The firewall is *referenced*, not provisioned: the module takes the shared
firewall's ENI as `firewall_route_target` and writes the `0.0.0.0/0` route to
it. Standing up the appliance itself would blow the budget on purpose and trip
the approval gate.

## Configuration

| Env var | Default | Notes |
|---------|---------|-------|
| `AWS_REGION` | `us-east-1` | Bedrock region |
| `BEDROCK_MODEL` | `us.anthropic.claude-sonnet-4-6` | `anthropic.` is added when missing |
| `GITOPS_REPO` | _(unset)_ | `owner/repo` for `--open-pr` of the Terraform flow. idp-platform is refused |
| `IDP_PLATFORM_DIR` | _(unset)_ | idp-platform checkout. The adapter reads its HEAD commit and never its working files |
| `IDP_GITHUB_APP_ID`, `IDP_GITHUB_APP_KEY` | _(unset)_ | For the adapter's `--open-pr`, the App's ID and the path of its private key, mode 600. A personal token is refused |
| `IDP_STATUS_URL`, `IDP_STATUS_TOKEN` | _(unset)_ | Status API address and the team's token |

## Output is a PR, not an apply

`copilot/render.py` writes tfvars, a module call, and a PR body to `out/`. With
`--open-pr` (and `GITOPS_REPO` + `gh` configured) it opens a real PR. `make
deploy`/`make destroy` are deliberately manual: a human merges the PR, then runs
`terraform apply`. The copilot never touches live infrastructure directly.
