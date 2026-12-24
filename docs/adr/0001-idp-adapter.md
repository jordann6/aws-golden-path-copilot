# ADR-0001: The copilot proposes platform claims through a versioned adapter

- **Status:** proposed
- **Date:** 2026-12-24

## Context

idp-platform v2 offers two resources, a Database and a WebService, on three clouds. A request becomes real only when a claim is merged into the platform repository. The copilot in this repository renders Terraform for AWS, and that path must not become a second way to build things the platform owns. The model reads text written by anyone, so its output cannot be trusted.

## Decision

`copilot/idp` turns a request into a claim pull request on idp-platform. The model makes one call and fills in one small form. Ordinary code decides everything else.

| Step | Module | What stops here |
|---|---|---|
| Sign-in | session.py | Anyone without a team. The person comes from GitHub and the teams from the platform catalog, the same rule Backstage uses |
| Request text | request.py | Text that names another team is refused, and text that names a cloud gets a question, before the model is called |
| Model | model.py | A reply that is not exactly one complete call |
| Fields | request.py | Any extra, missing or odd field, and any name or digest the person did not write |
| Platform state | platform.py | A checkout with local changes, a name already in use, a database that does not exist |
| Claim | claim.py | Anything that is not plain ASCII YAML |
| Validation | validator.py | Everything except exit 0 with all six checks passed |
| Cost | pricing.py | Nothing. It shows an estimate with a source and date for each price |
| Pull request | pull_request.py | Any file outside the team's claim and its catalog entity |

- The form has no field for a team, cloud, path, branch, command or approval. An answer that adds one is refused whole.
- The model never sees who is asking, and never sees a status answer. Its prose is dropped.
- Status answers become fixed sentences. A service is called released only when the state is released, the confirmation is ready, the running image is the requested one and the answer is under five minutes old.
- Dry run is the default. A real pull request needs `--open-pr`, a token in `IDP_GITHUB_TOKEN` and a typed yes after the cost is shown. The client refuses any GitHub operation that is not on its short list, and the list has no merge, review or branch update.
- Sending the same request twice returns the same pull request.

The adapter follows the contracts of idp-platform ADR-0030, copied into `copilot/idp/schemas`. validate-claim is behind `validator.py` and the status API is behind `status.py`, so a change to either touches one file.

## Alternatives rejected

| Option | Why not |
|---|---|
| Extend the existing tool loop | Its tools accept a team and an approval label from the model, and its output is Terraform |
| Let the model write the claim and rely on the validator | One missed rule would be enough. A form with no such field needs no rule |
| Give the model the validator's or status API's answers | They are text from other systems and would be a way to inject instructions |
| Push a branch with git | A git push can move main. The API client can only create a new branch |

## Consequences

- The adapter only creates. A new image for a running service goes through the Backstage deploy template, and other changes and deletions go through a reviewed pull request.
- A service asked for here gets the catalog entity of the Backstage web service template. The deploy template cannot pick it, because that entity has no repository annotation.
- The image must come from the repository named after the team and the service, or be the platform's reference app.
- Prices are read by hand into `data/idp-prices.yaml`, and the estimate says so once they are 90 days old. The Cloud SQL prices are marked unconfirmed because the page did not name the region.
- The cost center comes from `data/idp.yaml` until the platform catalog holds it.
- The web page in `web/` does not offer the adapter, because it has no sign-in.
- The abuse suite for acceptance scenario B9 is separate work.

A new version of either contract, or a third kind of claim, is the signal to revisit this.
