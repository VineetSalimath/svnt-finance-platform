"""Isolated Outlook settings for receivables; credentials never fall back to another module."""
from svnt import outlook_mail as shared
# Compatibility aliases for transport instrumentation.
msal = shared.msal
requests = shared.requests


def configuration():
    return shared.configuration('receivables')


def internal_address(address, config=None):
    return shared.internal_address(address, config or configuration())


class OutlookTransport(shared.OutlookTransport):
    def __init__(self):
        super().__init__('receivables')
