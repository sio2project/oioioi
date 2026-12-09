"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import KEEP, register

# Published content, written by portal owners and admins.
register("portals.Node", {"short_name": KEEP})
register("portals.NodeLanguageVersion", {"language": KEEP, "full_name": KEEP, "panel_code": KEEP})
register("portals.Portal", {"short_description": KEEP, "link_name": KEEP})
