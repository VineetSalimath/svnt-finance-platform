"""Isolated Outlook settings for pending_billing; credentials never fall back to another module."""
from svnt import outlook_mail as shared
# Compatibility aliases for transport instrumentation.
msal = shared.msal
requests = shared.requests
effective_cc = shared.effective_cc


def configuration():
    return shared.configuration('pending')


def internal_address(address, config=None):
    return shared.internal_address(address, config or configuration())


class OutlookTransport(shared.OutlookTransport):
    def __init__(self):
        super().__init__('pending')

    def send_project(self, email):
        from .graph_mail import send_project
        return send_project(email)
