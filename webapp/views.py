"""Shared platform home, authentication and stylesheet delivery."""
import hashlib
import hmac
from datetime import timedelta
from django.conf import settings
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.db.models import F
from django.http import FileResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from svnt.modules import available_modules
from .models import LoginThrottle, Run
# Compatibility for existing local scripts importing the report serializer.
from modules.bank_reconciliation.views import view_payload


def throttle_keys(request):
    # Do not trust forwarded IP headers; production reverse proxy should throttle too.
    values = ['user:' + request.POST.get('username', '').strip().lower(), 'ip:' + request.META.get('REMOTE_ADDR', '')]
    return [hmac.new(settings.SECRET_KEY.encode(), v.encode(), hashlib.sha256).hexdigest() for v in values]


@never_cache
@require_http_methods(['GET', 'POST'])
def sign_in(request):
    if request.user.is_authenticated:
        return redirect('home')
    context = {'entra_enabled': settings.ENTRA_ENABLED, 'local_login_enabled': settings.LOCAL_LOGIN_ENABLED}
    if not settings.LOCAL_LOGIN_ENABLED:
        return render(request, 'login.html', context, status=403 if request.method == 'POST' else 200)
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == 'POST':
        now = timezone.now()
        keys = throttle_keys(request)
        if LoginThrottle.objects.filter(key__in=keys, failures__gte=5, window_start__gt=now - timedelta(minutes=15)).exists():
            form.add_error(None, 'Too many sign-in attempts. Try again in 15 minutes.')
            return render(request, 'login.html', {**context, 'form': form}, status=429)
        if form.is_valid():
            login(request, form.get_user())
            LoginThrottle.objects.filter(key__in=keys).delete()
            return redirect('home')
        for key in keys:
            throttle, _ = LoginThrottle.objects.get_or_create(key=key, defaults={'window_start': now})
            if throttle.window_start < now - timedelta(minutes=15):
                LoginThrottle.objects.filter(key=key).update(failures=1, window_start=now)
            else:
                LoginThrottle.objects.filter(key=key).update(failures=F('failures') + 1)
    return render(request, 'login.html', {**context, 'form': form})


@require_POST
def sign_out(request):
    logout(request)
    return redirect('login')


@never_cache
@login_required
@require_http_methods(['GET', 'POST'])
def home(request):
    if request.method == 'POST':
        # Accept an upload from a reconciliation form opened before the upgrade.
        # The module's own authentication/permission checks still apply.
        from modules.bank_reconciliation.views import home as reconciliation_home
        return reconciliation_home(request)
    modules = available_modules(request.user)
    recent_runs = Run.objects.filter(user=request.user)[:5] if any(m.slug == 'reconciliation' for m in modules) else []
    return render(request, 'home.html', {'modules': modules, 'recent_runs': recent_runs})


def stylesheet(request):
    return FileResponse((settings.BASE_DIR / 'static' / 'app.css').open('rb'), content_type='text/css')
