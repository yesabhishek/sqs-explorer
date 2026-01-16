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
    path('queues/<str:connection_id>/<path:queue_url_encoded>/refresh/', views.refresh_queue, name='refresh_queue'),
    path('api/messages/load-more/<str:connection_id>/', views.load_more_messages, name='load_more_messages'),
    # Playground routes
    path('playground/<str:connection_id>/', views.playground, name='playground'),
    path('api/playground/send/<str:connection_id>/', views.playground_send_message, name='playground_send'),
    path('api/playground/bulk/<str:connection_id>/', views.playground_bulk_send, name='playground_bulk'),
    path('api/playground/poll/<str:connection_id>/', views.playground_poll_messages, name='playground_poll'),
    path('api/queue/create/<str:connection_id>/', views.create_queue_view, name='create_queue'),
    path('api/queue/delete/<str:connection_id>/', views.delete_queue_view, name='delete_queue'),
]
