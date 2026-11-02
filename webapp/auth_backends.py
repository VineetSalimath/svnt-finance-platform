from django.conf import settings
from django.contrib.auth.backends import ModelBackend
from .models import EntraIdentity


class LocalBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if settings.LOCAL_LOGIN_ENABLED:
            return super().authenticate(request, username, password, **kwargs)

    def get_user(self, user_id):
        if settings.LOCAL_LOGIN_ENABLED:
            return super().get_user(user_id)


class EntraBackend(ModelBackend):
    def authenticate(self, request, **kwargs):
        # Only the server-side OAuth callback may create an Entra session.
        return None

    def get_user(self, user_id):
        if not settings.ENTRA_ENABLED:
            return None
        if not EntraIdentity.objects.filter(user_id=user_id, tenant_id=settings.ENTRA_TENANT_ID).exists():
            return None
        return super().get_user(user_id)
