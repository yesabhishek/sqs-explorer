from django.urls import path, re_path

from . import views

# SQS queue names, so nothing else can reach a view that takes one.
QUEUE = r"(?P<name>[\w-]{1,80}(?:\.fifo)?)"

urlpatterns = [
    path("", views.flow, name="flow"),
    re_path(rf"^flow/{QUEUE}/$", views.lane, name="lane"),
    path("queues/", views.queues, name="queues"),
    path("new-queue/", views.new_queue, name="new_queue"),
    re_path(rf"^queues/{QUEUE}/$", views.queue, name="queue"),
    re_path(rf"^queues/{QUEUE}/look/$", views.look, name="look"),
    re_path(rf"^queues/{QUEUE}/send/$", views.send, name="send"),
    re_path(rf"^queues/{QUEUE}/retry/$", views.retry, name="retry"),
    re_path(rf"^queues/{QUEUE}/delete-message/$", views.delete_message, name="delete_message"),
    re_path(rf"^queues/{QUEUE}/empty/$", views.empty_queue, name="empty_queue"),
    re_path(rf"^queues/{QUEUE}/delete/$", views.delete_queue, name="delete_queue"),
    path("activity/", views.activity, name="activity"),
    path("connect/", views.connect, name="connect"),
    path("connect/sample/", views.connect_sample, name="connect_sample"),
    path("connect/use/", views.use_connection, name="use_connection"),
    path("connect/remove/", views.remove_connection, name="remove_connection"),
    path("healthz/", views.health, name="health"),
]
