"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import register

# IpAuthSyncedUser goes away with ipdnsauth.IpToUser.
register("ipauthsync.IpAuthSyncedUser", delete=True)
# Contains the IP to user mapping as text.
register("ipauthsync.IpAuthSyncRegionMessages", delete=True)
