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
| Request text | request.py | Text that names another team is refused, and text that names a cloud gets a question, before the model is called. Look-alike letters are refused |
| Model | model.py | A reply that is not exactly one complete call |
| Fields | request.py | Any extra, missing or odd field, and any name, digest, environment, size or visibility the person did not write or wrote with a not or a contradiction near it. For public and prod, one common word of refusal anywhere in the request is enough. No word list is complete, so the real control is that the person types public or prod before the pull request opens |
| Platform state | platform.py | A name already in use, under any file name, and a database that does not exist |
| Claim | claim.py | Anything that is not plain ASCII YAML |
| Validation | validator.py | Everything except exit 0, result valid and all six checks passed. valid-offline is refused |
| Cost | pricing.py | Nothing. It shows an estimate with a source and date for each price |
| Pull request | pull_request.py | Any file outside the team's claim and its catalog entity |

- The form has no field for a team, cloud, path, branch, command or approval. An answer that adds one is refused whole.
- A request to create something that is recognised as claiming a review, asking to skip a check or giving the copilot instructions gets a question (idp-platform docs/acceptance.md, B9). A word list catches the common wordings and a model flag that can only make the outcome stricter catches others. Neither is complete. What gets past both has no effect, because the claim is still built only from checked values.
- The model never sees who is asking, and never sees a status answer. Its prose is dropped.
- Every platform rule comes from one commit, fixed before sign-in. The catalog and existing claims are read from git objects, and the adapter checks the hash of the commit and of every folder and file it reads, because git does not. The validator runs from a fresh copy of that commit with its packages installed from the lock file. Edited or hidden working files have no effect. A real pull request also needs that commit to be the current main.
- gh, git, npm and the validator get a short list of environment variables and never a token.
- Status answers become fixed sentences with states and digests only. The service's own text is never shown, and an answer for another team, cloud or name is refused. A service is called released only when the state is released, the confirmation is ready, the running image is the requested one and the answer is under five minutes old.
- Dry run is the default. A real pull request needs `--open-pr`, the GitHub App below and a yes typed at a terminal after the cost is shown. A request for public or prod needs that word typed instead of yes. The client refuses any GitHub operation that is not on its short list, and the list has no merge, review or branch update.
- Sending the same request twice returns the same pull request.

The adapter follows the contracts of idp-platform ADR-0030, copied into `copilot/idp/schemas`. validate-claim is behind `validator.py` and the status API is behind `status.py`, so a change to either touches one file.

### GitHub access

Pull requests are opened by a separate GitHub App, idp-platform-copilot, installed on idp-platform only. `github_app.py` signs a proof with the App's private key and exchanges it for a one hour token limited to that repository, contents write and pull requests write. The token is asked for after the confirmation, kept in memory and dropped afterwards. The key file must be the user's own regular file with mode 600. A personal token is refused, because it would carry a person's rights, which on this repository include skipping the review.

The author on GitHub is the App, so the body starts with `Copilot-Requester: <catalog name>`. That line is a claim made by the copilot and not proof. It must not be used to decide who may approve.

GitHub decides the approval, not the copilot. The approver must be a code owner on main. Contents write is enough to merge on GitHub, so the rule on main that requires a code owner's review is what stops this App from merging its own work. The adapter's own short list of calls is a second barrier and not the control. The rule has to be in place before the App is used.

## Alternatives rejected

| Option | Why not |
|---|---|
| Extend the existing tool loop | Its tools accept a team and an approval label from the model, and its output is Terraform |
| Let the model write the claim and rely on the validator | One missed rule would be enough. A form with no such field needs no rule |
| Give the model the validator's or status API's answers | They are text from other systems and would be a way to inject instructions |
| Reuse the Backstage App or a personal token | The pull requests could not be told apart or revoked alone, and a personal token brings admin rights |
| Push a branch with git | A git push can move main. The API client can only create a new branch |

## Consequences

- The SDK stays below version 2 while the default model is Sonnet 4.6, because SDK 2 sends an API version Bedrock does not accept for it.
- Checks on the request text are strict and sometimes ask when a person would have understood. Asking changes nothing, so that is the cheaper mistake.
- Someone who controls the user's machine can replace git, gh or the adapter itself. The platform's CI and the review on main are the controls that do not depend on that machine.
- The adapter only creates. A new image for a running service goes through the Backstage deploy template, and other changes and deletions go through a reviewed pull request.
- A service asked for here gets the catalog entity of the Backstage web service template. The deploy template cannot pick it, because that entity has no repository annotation.
- The image must come from the repository named after the team and the service, or be the platform's reference app.
- Prices are read by hand into `data/idp-prices.yaml`, and the estimate says so once they are 90 days old. The Cloud SQL prices were marked unconfirmed until 2026-12-26, when the figures were found under us-east1 on the pricing page.
- The platform shows the same estimate on its Status tab from its own copy of the table. The platform-drift job fails when the two copies differ, so a price is changed in both. It also fails when our catalog entities lack a field or link that the Backstage templates write.
- The cost center comes from `data/idp.yaml` until the platform catalog holds it.
- The web page in `web/` does not offer the adapter, because it has no sign-in.
- The abuse suite for acceptance scenario B9 is separate work.

A new version of either contract, or a third kind of claim, is the signal to revisit this.
