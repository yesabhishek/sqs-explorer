"""
Explorer URL Configuration
"""

from django.urls import path
from . import views

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('connections/add/', views.add_connection, name='add_connection'),
    path('connections/remove/<str:connection_id>/', views.remove_connection, name='remove_connection'),
    path('connections/test/', views.test_connection, name='test_connection'),
    path('queues/<str:connection_id>/', views.queue_list, name='queue_list'),
    path('queues/<str:connection_id>/<path:queue_url_encoded>/', views.queue_details, name='queue_details'),
    path('api/refresh/<str:connection_id>/<path:queue_url_encoded>/', views.refresh_queue, name='refresh_queue'),
]
