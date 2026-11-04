from django.urls import path
from . import views
from . import workflow_views

app_name = 'pending_billing'
urlpatterns = [
    path('finance-review/', workflow_views.snapshots, name='snapshot_review'),
    path('replies/', workflow_views.inbox, name='reply_inbox'),
    path('replies/<int:pk>/', workflow_views.reply_review, name='reply_review'),
    path('scopes/<uuid:pk>/accounts-review/', workflow_views.accounts_review, name='accounts_review'),
    path('scopes/<uuid:pk>/invoice-raised/', workflow_views.invoice_raised, name='invoice_raised'),
    path('', views.dashboard, name='dashboard'),
    path('new/', views.edit, name='create'),
    path('staff/', views.staff_directory, name='staff_directory'),
    path('scopes/<uuid:pk>/assign/', views.assign_followup, name='assign_followup'),
    path('scopes/<uuid:pk>/', views.detail, name='detail'),
    path('scopes/<uuid:pk>/edit/', views.edit, name='edit'),
    path('scopes/<uuid:pk>/follow-up/', views.action, {'kind': 'followup'}, name='followup'),
    path('scopes/<uuid:pk>/adjustment/', views.action, {'kind': 'adjustment'}, name='adjustment'),
    path('scopes/<uuid:pk>/link/', views.action, {'kind': 'link'}, name='link'),
    path('scopes/<uuid:pk>/allocations/<int:allocation_id>/reverse/', views.reverse_link, name='reverse'),
    path('imports/', views.imports, name='imports'),
    path('imports/<uuid:pk>/', views.import_review, name='import_review'),
    path('settings/', views.settings_view, name='settings'),
    path('notifications/', views.notifications, name='notifications'),
]
