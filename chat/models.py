import uuid

from django.conf import settings
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.core.validators import MinValueValidator
from django.db import models

from account.models import User
from backend.models import BaseModel
from backend.models import SoftDeletionModel
from backend.settings import MAX_FILE_SIZE_PERMITTED

from .enum import AttachmentType
from .enum import MessageType


def chatroom_message_Attachment_uploads(instance, filename):
    return f'chatroom_message_Attachment_uploads/{instance.chat.chat_id}/{filename}'

def validate_file_size(value):
    """
    Validate that the file size does not exceed the maximum allowed size.
    """
    if value.size > MAX_FILE_SIZE_PERMITTED:
        raise ValidationError(f"File size exceeds the maximum limit of {MAX_FILE_SIZE_PERMITTED / (1024 * 1024)} MB.")
    return value

class Chat(BaseModel,SoftDeletionModel):
    chat_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, unique=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='chats')
    avatar = models.ForeignKey('personas.Avatar', on_delete=models.CASCADE)
    last_message = models.ForeignKey(
        'Message',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='last_message_in_chatroom'
    )
    total_conversation_cost = models.DecimalField(
        max_digits=30,
        decimal_places=10,
        default=0.00,
        validators=[MinValueValidator(0.00), MaxValueValidator(1000000.00)],
        help_text="Total cost of the conversation in USD."
    )
    country = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="Country from the user is chatting."
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'avatar'],
                condition=models.Q(deleted_at__isnull=True),
                name='unique_active_user_avatar_chat'
            )
        ]

    def __str__(self):
        return  f"Chat {self.avatar.name}"


class Message(BaseModel,SoftDeletionModel):
    """
    Represents a message sent in a chat room.
    """
    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        unique=True
    )
    chat = models.ForeignKey(Chat, related_name='messages', on_delete=models.CASCADE)

    human_message = models.TextField(null=True, blank=True)
    avatar_message = models.TextField(null=True, blank=True)

    human_message_timestamp = models.DateTimeField(null=True, blank=True)
    avatar_message_timestamp = models.DateTimeField(null=True, blank=True)

    db_query = models.TextField(null=True, blank=True)

    message_type = models.CharField(
        max_length=10, choices=MessageType, default=MessageType.TEXT
    )
    message_cost = models.JSONField(
        default=dict,
        help_text="Stores the cost details in JSON format, e.g., {'input_cost': 0.00, 'close_cost': 0.00}."
    )

    def save(self, *args, **kwargs):
        # If human_message exists and timestamp not set, set it
        if self.human_message and not self.human_message_timestamp:
            self.human_message_timestamp = timezone.now()

        # If avatar_message exists and timestamp not set, set it
        if self.avatar_message and not self.avatar_message_timestamp:
            self.avatar_message_timestamp = timezone.now()

        super().save(*args, **kwargs)

    def __str__(self):
        return str(self.avatar_message)


class Attachment(BaseModel,SoftDeletionModel):
    """
    Represents an attachment related to a message.
    Supports images, videos, audio, and other files.
    """
    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
        unique=True
    )
    message = models.ForeignKey(
        Message, related_name='attachments', on_delete=models.CASCADE,null=True, blank=True
    )
    chat = models.ForeignKey(Chat, on_delete=models.CASCADE, related_name="attachments")
   
    file = models.FileField(upload_to=chatroom_message_Attachment_uploads,validators=[validate_file_size], max_length=255)
    attachment_type = models.CharField(
        max_length=10,
        choices=AttachmentType.choices,
        default=AttachmentType.FILE
    )

    def __str__(self):
        return f"Attachment {self.id} ({self.attachment_type})"


class Theme(models.Model):
    """
    Conversation themes for AI starter messages.
    """
    name = models.CharField(max_length=100, unique=True)   # e.g. "Morning", "Flirty"
    description = models.TextField(blank=True, null=True)  # Optional extra context
    is_active = models.BooleanField(default=True)          # Can deactivate without deleting

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({'Active' if self.is_active else 'Inactive'})"
