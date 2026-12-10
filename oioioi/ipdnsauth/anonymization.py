"""Anonymization rules, see :mod:`oioioi.base.anonymization`."""

from oioioi.base.anonymization import register

# IP addresses and hostnames of participants' computers.
register("ipdnsauth.IpToUser", delete=True)
register("ipdnsauth.DnsToUser", delete=True)
