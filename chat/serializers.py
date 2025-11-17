from django.conf import settings
from rest_framework import serializers
import logging

from chat.enum import AttachmentType
from personas.models import Avatar

from .models import Attachment
from .models import Chat
from .models import Message
activity_logger = logging.getLogger(__name__)


class AvatarSerializer(serializers.ModelSerializer):
    """
    AvatarSerializer

    Serializes avatar details for use in chat and message APIs.

    Fields:
        - id: Unique identifier for the avatar.
        - name: Display name of the avatar.
        - status: Current status (e.g., active/inactive).
        - cover_image: Image associated with the avatar.
    """
    class Meta:
        model = Avatar
        fields = ['id', 'name', 'status', 'cover_image']


class AttachmentReadSerializer(serializers.ModelSerializer):
    """
    AttachmentReadSerializer

    Serializes message attachments with status information.

    Fields:
        - id: Unique identifier for the attachment.
        - file: URL to the attached file.
        - status: Status of image generation (pending/completed/failed).
        - attachment_type: Type of attachment (e.g., file, image, etc.).
    """
    status = serializers.SerializerMethodField()
    file = serializers.SerializerMethodField()
    is_dummy = serializers.SerializerMethodField()
    required_tokens = serializers.SerializerMethodField()

    class Meta:
        model = Attachment
        fields = ['id', 'file', 'status', 'attachment_type', 'is_dummy', 'required_tokens']

    def get_status(self, obj):
        """
        Get the status from the related PendingImageJob if it exists.
        """
        # Check if there's a related PendingImageJob for this attachment
        pending_job = getattr(obj, 'image_job', None)
        if pending_job:
            return pending_job.status

        # If no pending job exists, assume it's pending
        # (for older attachments that don't have job tracking)
        return 'pending'
    
    def get_required_tokens(self, obj):
        """
        Get the required tokens from the related PendingImageJob if it exists.
        """
        return getattr(settings, "IMAGE_GENERATION_REQUIRED_TOKENS", 2)

    def get_file(self, obj):
        request = self.context.get('request')
        file_url = obj.file.url if obj.file else None

        # Fallback if no file
        if not file_url:
            return None

        # ✅ Check for dummy static path
        dummy_path = "static/avatars/dummy/boyfriend-images/02_A_young_man_with_light_body_hair_subtle_and_natu.jpeg"
        if dummy_path in file_url:
            # Always return fixed absolute static URL
            return f"{settings.BE_DOMAIN}/{dummy_path}"

        # ✅ Otherwise, return the real file URL
        if request is not None:
            return request.build_absolute_uri(file_url)
        return file_url
    

    def get_is_dummy(self, obj):
        """
        Check if the attachment file is a dummy placeholder image.
        """
        dummy_path = "static/avatars/dummy/boyfriend-images/02_A_young_man_with_light_body_hair_subtle_and_natural_look.jpeg"

        return "static/avatars/dummy/boyfriend-images/02_A_young_man_with_light_body_hair_subtle_and_" in obj.file.name

class AttachmentSerializer(serializers.ModelSerializer):
    """
    AttachmentSerializer

    Serializes message attachments.

    Fields:
        - id: Unique identifier for the attachment.
        - file: URL to the attached file.
        - status: Status of image generation (pending/completed/failed).
        - attachment_type: Type of attachment (e.g., file, image, etc.).
    """
    status = serializers.SerializerMethodField()

    class Meta:
        model = Attachment
        fields = ['id', 'file', 'attachment_type', 'status']

    def get_status(self, obj):
        """
        Get the status from the related PendingImageJob if it exists.
        """
        # Check if there's a related PendingImageJob for this attachment
        pending_job = getattr(obj, 'image_job', None)
        if pending_job:
            return pending_job.status
        
        # If no pending job exists, assume it's completed
        return 'completed'


class MessageSerializer(serializers.ModelSerializer):
    attachments = serializers.SerializerMethodField()
    chat_message_type = serializers.SerializerMethodField()
    user_subscription_status = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = [
            'id',
            'chat',
            'human_message',
            'avatar_message',
            'human_message_timestamp',
            'avatar_message_timestamp',
            'chat_message_type',
            'attachments',
            'user_subscription_status',
        ]

    def get_attachments(self, obj):
        first_attachment = obj.attachments.first()
        if first_attachment:
            return AttachmentReadSerializer(first_attachment, context=self.context).data
        return None

    def get_chat_message_type(self, obj):
        """
        Prefer explicit chat_message_type, fallback to attachment-based detection.
        """
        if hasattr(obj, "attachments") and obj.attachments.exists():
            return "image"
        return "text"
      
    def get_user_subscription_status(self, obj):
        """
        Determine the user's chat status:
        - 'subscribe_now' → No active subscription
        - 'insufficient_tokens' → Active subscription but no tokens
        - 'subscribed' → Active and has tokens
        """
        try:
            # Get user safely from object
            user = getattr(getattr(obj, "chat", None), "user", None) or getattr(obj, "user", None)
            if not user:
                return "unknown"

            # Subscription status
            is_subscription_active = getattr(user, "isCurrentlyEnabledSubscription", False)

            # Free message count (optional)
            free_count = getattr(getattr(user, "setting", None), "free_message_count", 0)
            is_free_message_over = free_count <= 0

            # Token count
            user_tokens = getattr(user, "remaining_tokens", 0)

            # Decide final status
            if not is_subscription_active:
                return "subscribe_now"
            elif user_tokens <= 0:
                return "insufficient_tokens"
            else:
                return "subscribed"

        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.exception(f"Error computing status for obj {obj}: {e}")
            return "unknown"



class ChatSerializer(serializers.ModelSerializer):
    """
    ChatSerializer

    Serializes chat data, including:
        - Avatar info.
        - Last message in the chat.

    Fields:
        - chat_id: Unique chat UUID.
        - user: ID of the user who owns the chat.
        - avatar: Serialized avatar data.
        - last_message: Serialized last message in this chat.
        - created_at: Timestamp when the chat was created.
        - updated_at: Timestamp when the chat was last updated.
    """
    last_message = MessageSerializer(read_only=True)
    avatar = AvatarSerializer(read_only=True)

    class Meta:
        model = Chat
        fields = [
            'chat_id',
            'user',
            'avatar',
            'last_message',
            'created_at',
            'updated_at',
        ]

class AttachmentUploadSerializer(serializers.ModelSerializer):
    """
    Serializer for uploading media/attachments.

    Fields:
        - chat: UUID of the related chat.
        - file: File to upload.
        - attachment_type: Optional (defaults to FILE, but can be IMAGE, VIDEO, etc.).
    """
    chat = serializers.UUIDField()
    attachment_type = serializers.ChoiceField(choices=AttachmentType.choices, required=False)

    class Meta:
        model = Attachment
        fields = ['chat', 'file', 'attachment_type']

    def validate_chat(self, value):
        """
        Ensure the chat exists and belongs to the current user.
        """
        user = self.context['request'].user
        try:
            chat = Chat.objects.get(chat_id=value, user=user)
        except Chat.DoesNotExist:
            raise serializers.ValidationError("Chat not found or you do not have permission.")
        return chat

    def create(self, validated_data):
        """
        Create the attachment instance.
        """
        chat = validated_data.pop('chat')
        return Attachment.objects.create(chat=chat, **validated_data)