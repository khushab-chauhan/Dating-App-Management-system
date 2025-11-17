from django.urls import include
from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import AttachmentUploadView
from .views import ChatViewSet
from .views import GenerateMessageImageNoTokensView
from .views import GenerateMessageImageView
from .views import MessageListByChatView

router = DefaultRouter()
router.register(r'chats', ChatViewSet, basename='chat')

urlpatterns = [
    # ViewSet routes (list, create, retrieve, delete for Chat)
    path('', include(router.urls)),

    # Custom message routes
    path('chats/<uuid:chat_id>/messages/', MessageListByChatView.as_view(), name='chat-messages'),
    path('chats/<uuid:chat_id>/upload-attachment/', AttachmentUploadView.as_view(), name='upload-attachment'),
    path('generate-message-image/<uuid:message_id>/', GenerateMessageImageView.as_view(), name='generate-message-image'),
    path('generate-message-image-free/<uuid:message_id>/', GenerateMessageImageNoTokensView.as_view(), name='generate-message-image-free'),
]