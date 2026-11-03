from django.urls import include, path
from webapp import views
from webapp import entra
from modules.bank_reconciliation import views as reconciliation_views

urlpatterns = [
    path('pending-billing/', include('modules.pending_billing.urls')),
    path('receivables/', include('modules.receivables.urls')),
    path('', views.home, name='home'),
    path('login/', views.sign_in, name='login'),
    path('logout/', views.sign_out, name='logout'),
    path('auth/microsoft/start/', entra.start, name='microsoft_login'),
    path('auth/microsoft/callback/', entra.callback, name='microsoft_callback'),
    path('reconciliation/', include('modules.bank_reconciliation.urls')),
    # Saved links remain functional with identical access and owner checks.
    path('runs/<uuid:run_id>/', reconciliation_views.detail, name='detail'),
    path('runs/<uuid:run_id>/download/', reconciliation_views.download, name='download'),
    path('assets/app.css', views.stylesheet, name='stylesheet'),
]
