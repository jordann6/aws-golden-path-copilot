# Platform contracts used by the adapter

Copies of the files in jordann6/idp-platform `contracts/` at commit b577cdb (ADR-0030). The platform owns them. Do not edit them here. To update, copy them again and run the tests with `IDP_PLATFORM_DIR` set to an idp-platform checkout, which fails when these copies differ from it. The `platform-drift` CI job does the same against the platform's main branch, on every pull request and once a week.
