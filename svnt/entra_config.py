"""Validate deployment-supplied identity settings without contacting Microsoft."""
from urllib.parse import urlsplit
from uuid import UUID
from django.core.exceptions import ImproperlyConfigured


def validate_entra_config(*, enabled, local_login, tenant, client, secret, redirect_uri, local, allowed_hosts):
    if not enabled:
        if not local_login:
            raise ImproperlyConfigured('Enable Microsoft sign-in before disabling local login.')
        return
    try:
        UUID(tenant)
        UUID(client)
    except (ValueError, TypeError, AttributeError):
        raise ImproperlyConfigured('Microsoft tenant and client IDs must be GUIDs.') from None
    if not secret:
        raise ImproperlyConfigured('Set SVNT_ENTRA_CLIENT_SECRET in the protected process environment.')
    try:
        url = urlsplit(redirect_uri)
        _ = url.port
    except ValueError:
        raise ImproperlyConfigured('Invalid Microsoft redirect URI.') from None
    if (not url.hostname or url.username or url.password or url.query or url.fragment
            or url.path != '/auth/microsoft/callback/' or url.hostname not in allowed_hosts
            or url.scheme not in ('https', 'http')):
        raise ImproperlyConfigured('Microsoft redirect URI must use an explicit allowed host and /auth/microsoft/callback/.')
    if url.scheme == 'http' and not (local and url.hostname == 'localhost'):
        raise ImproperlyConfigured('Microsoft sign-in requires HTTPS except for local testing on localhost.')
    if not local and url.hostname in ('localhost', '127.0.0.1'):
        raise ImproperlyConfigured('Production Microsoft sign-in requires the server HTTPS hostname.')
