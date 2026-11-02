from django.urls import path
from . import views

app_name='receivables'
urlpatterns=[
    path('',views.dashboard,name='dashboard'),
    path('new/<str:kind>/',views.edit,name='create'),
    path('items/<uuid:pk>/',views.detail,name='detail'),
    path('items/<uuid:pk>/edit/',views.edit,name='edit'),
    path('items/<uuid:pk>/payment/',views.movement,name='movement'),
    path('items/<uuid:pk>/follow-up/',views.followup,name='followup'),
    path('items/<uuid:pk>/reschedule/',views.reschedule,name='reschedule'),
    path('items/<uuid:pk>/draft/',views.customer_draft,name='draft'),
    path('imports/',views.imports,name='imports'),
    path('imports/<uuid:pk>/',views.import_review,name='import_review'),
    path('settings/',views.settings_view,name='settings'),
    path('notifications/',views.notifications,name='notifications'),
]
