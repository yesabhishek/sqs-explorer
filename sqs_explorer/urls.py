"""
URL configuration for sqs_explorer project.
"""

from django.urls import path, include

urlpatterns = [
    path('', include('explorer.urls')),
]
