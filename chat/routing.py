from django.urls import re_path

from . import consumers

websocket_urlpatterns = [
    re_path(r'ws/chat/(?P<chat_id>[\w-]+)/$', consumers.ChatConsumer.as_asgi()),

    re_path(
        r'ws/image-generation/(?P<avatar_id>\d+)/$',
        consumers.ImageGenerationConsumer.as_asgi()
    ),
]