from django.urls import path
from . import views

app_name = 'reconciliation'
urlpatterns = [
    path('', views.home, name='home'),
    path('runs/<uuid:run_id>/', views.detail, name='detail'),
    path('runs/<uuid:run_id>/download/', views.download, name='download'),
]
