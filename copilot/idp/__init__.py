"""IDP adapter: turns a request into a claim pull request on idp-platform.

The model only fills in a small structured request (model.py). Everything that
decides anything is ordinary code. See docs/adr/0001-idp-adapter.md.
"""

ADAPTER_VERSION = "v1"
