"""Packaged trust root of the component manager.

``keyset.json`` (the production components keyset) is committed here by the maintainer, never by
an agent (docs/design/component-manager.md §4.5). Until it exists, the official component source
cannot be verified and the manager says so; tests and local builds pass an explicit trust root.
"""
