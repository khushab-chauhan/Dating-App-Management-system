import logging
import os
import random 
from django.conf import settings
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.db.models import Case
from django.db.models import DateTimeField
from django.db.models import F
from django.db.models import IntegerField
from django.db.models import Value
from django.db.models import When
from django.db.models.functions import Coalesce
from django.db.models.functions import Greatest
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from openai import OpenAI
from rest_framework import generics
from rest_framework import status
from rest_framework import viewsets
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from account.authentication import GuestAndUserJWTAuthentication
from account.models import GuestUser
from account.permission import IsAuthenticatedUserOrGuest
from backend import messages
from backend.decorators import has_active_subscription_and_tokens
from backend.decorators import with_geoip
from chat.nudity_guard import is_prompt_allowed
from chat.pagination import ChatCursorPagination
from chat.pagination import ChatMessageCursorPagination
from personas.enum import Visibility
from personas.image_generation import start_image_generation_with_webhook
from personas.management.commands.create_avatars import BOYS_POSES, GIRLS_POSES
from personas.models import Avatar
from personas.utils import get_gender_from_persona_type

from .models import Attachment
from .models import Chat
from .models import Message
from .serializers import AttachmentSerializer
from .serializers import AttachmentUploadSerializer
from .serializers import AvatarSerializer
from .serializers import ChatSerializer
from .serializers import MessageSerializer

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

activity_logger = logging.getLogger(__name__)

class ChatViewSet(viewsets.ModelViewSet):
    """
    ChatViewSet

    ViewSet for managing user chats. Supports listing and deleting chats.
    Restricts access to chats owned by the authenticated user.

    apis :
        - list: domain/chat/chats/
        - destroy: domain/chat/chats/{chat_id}/
     
    Features:
        - List user chats with cursor pagination.
        - Delete a chat.

    Methods:
        get_queryset():
            Returns chats belonging to the current user.
        _get_avatar_or_403(avatar_id):
            Fetches avatar; raises error if private and owned by another user.
        list():
            Lists paginated user chats with success message.
        destroy():
            Deletes an existing chat.
    """

    serializer_class = ChatSerializer
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]
    lookup_field = 'chat_id'
    pagination_class = ChatCursorPagination

    def get_queryset(self):
        """
        Chats for the authenticated user, annotated for pagination ordering:
          - has_message: 1 if last_message exists else 0
          - last_activity: latest of avatar/human timestamps, fallback to last_message.created_at
        """
        # Handle GuestUser → no chats
        user = self.request.user
        if isinstance(user, GuestUser):
            activity_logger.info("Guest user %s requested chats — returning empty list.", user.id)
            return Chat.objects.none()

        activity_logger.info("Fetching chats for user %s", user.id)
        qs = (
            Chat.objects
            .filter(user=user)
            .select_related('last_message')
            .annotate(
                has_message=Case(
                    When(last_message__isnull=False, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                ),
                last_activity=Coalesce(
                    Greatest(
                        # Prefer whichever timestamp is present and latest
                        Coalesce(
                            F('last_message__avatar_message_timestamp'),
                            F('last_message__human_message_timestamp'),
                        ),
                        F('last_message__created_at'),
                        output_field=DateTimeField(),
                    ),
                    # If no last_message, keep NULL; has_message drives those to the bottom
                    Value(None, output_field=DateTimeField()),
                ),
            )
            # Not required (paginator will apply), but helps for non-cursor paths/tests:
            .order_by('-has_message', '-last_activity', '-chat_id')
        )
        activity_logger.info("Fetched chats queryset for user %s", user.id)
        return qs

    def _get_avatar_or_403(self, avatar_id):
        """
        Helper: Fetch avatar by ID. If avatar is private and belongs to another user,
        raise 403 Forbidden. Raises 404 if avatar not found.
        """
        activity_logger.info("Fetching avatar %s for user %s", avatar_id, self.request.user.id)
        try:
            avatar = Avatar.objects.get(id=avatar_id)
        except Avatar.DoesNotExist:
            activity_logger.info("Avatar %s not found", avatar_id)
            raise NotFound(detail="Avatar not found.")

        if avatar.visibility == Visibility.PRIVATE and avatar.user != self.request.user:
            activity_logger.info("User %s attempted to access private avatar %s", self.request.user.id, avatar_id)
            raise PermissionDenied(detail="You are not allowed to create a chat with this private avatar.")
        activity_logger.info("Avatar %s validated for user %s", avatar_id, self.request.user.id)
        return avatar

    @method_decorator(with_geoip, name="dispatch")
    def create(self, request, *args, **kwargs):
        """
        Create a new chat for an avatar.

        Steps:
            - Validate 'avatar' field in request data.
            - Fetch avatar; enforce visibility checks.
            - Check if a chat with this avatar already exists for user.
            - If exists, return existing chat.
            - Else, create a new chat and return serialized data.

        returns:
            - 201 Created with chat data if successful.
            - 400 Bad Request if 'avatar' field is missing.
            - 200 OK with existing chat data if a chat already exists.
        """
        activity_logger.info("User %s attempting to create chat", request.user.id)
        avatar_id = request.data.get('avatar')
        country = getattr(request, "user_country", None)
        activity_logger.info("User is creating chat from %s", country)

        if not avatar_id:
            activity_logger.info("User %s failed to create chat - missing avatar field", request.user.id)
            return Response({"error": "The 'avatar' field is required."}, status=status.HTTP_400_BAD_REQUEST)

        avatar = self._get_avatar_or_403(avatar_id)

        existing_chat = Chat.objects.filter(
            user=request.user, avatar_id=avatar_id).first()
        if existing_chat:
            if existing_chat.country != country:
                existing_chat.country = country
                existing_chat.save(update_fields=["country"])
            activity_logger.info("Chat already exists for user %s and avatar %s", request.user.id, avatar_id)
            serializer = self.get_serializer(
                existing_chat, context={"request": request})
            return Response(
                {"message": messages.CHAT_ALREADY_EXISTS, "chat": serializer.data},
                status=status.HTTP_200_OK
            )

        chat = Chat.objects.create(user=request.user, avatar_id=avatar_id, country=country)
        activity_logger.info("New chat created for user %s with avatar %s", request.user.id, avatar_id)
        serializer = self.get_serializer(chat, context={"request": request})
        return Response(
            {"message": messages.CHAT_CREATE_SUCCESS, "chat": serializer.data},
            status=status.HTTP_201_CREATED
        )

    def list(self, request, *args, **kwargs):
        """
        List user chats with cursor pagination.
        """
        activity_logger.info("User %s fetching chat list", request.user.id)
        queryset = self.get_queryset()
        page = self.paginate_queryset(queryset)

        serializer = (
            self.get_serializer(page, many=True, context={"request": request})
            if page is not None
            else self.get_serializer(queryset, many=True, context={"request": request})
        )

        if page is not None:
            response_data = self.get_paginated_response(serializer.data).data
            response_data["message"] = messages.CHAT_FETCH_SUCCESS
            
            activity_logger.info("User %s fetched paginated chat list", request.user.id)
            return Response(response_data, status=status.HTTP_200_OK)

        activity_logger.info("User %s fetched full chat list", request.user.id)
        return Response(
            {
                "success": True,
                "status_code": 200,
                "message": messages.CHAT_FETCH_SUCCESS,
                "data": {"results": serializer.data, "next": None, "previous": None},
            },
            status=status.HTTP_200_OK,
        )


    def destroy(self, request, *args, **kwargs):
        """
        Delete a user chat.

        Steps:
            - Fetch chat by chat_id (enforced by lookup_field).
            - Perform deletion.
            - Return custom success message.

        returns:
            - 204 No Content if successful.
            - 404 Not Found if chat does not exist.
        """
        activity_logger.info("User %s deleting chat", request.user.id)
        instance = self.get_object()
        self.perform_destroy(instance)
        activity_logger.info("Chat %s deleted by user %s", instance.chat_id, request.user.id)
        return Response({"message": messages.CHAT_DELETE_SUCCESS}, status=status.HTTP_204_NO_CONTENT)


class MessageListByChatView(generics.ListAPIView):
    """
    MessageListByChatView

    Lists messages belonging to a specific chat owned by the authenticated user.
    Adds avatar information once at the top level of the response (outside paginated results).
    
    apis:
        - list: domain/chat/chats/<uuid:chat_id>/messages/

    Features:
        - Supports cursor pagination for infinite scroll.
        - Ensures users can only see messages from their own chats.
        - Includes serialized avatar data outside the "results" list.
        - Adds custom success message in the response.
    
    methods:
        get_queryset():
            Returns messages for the specified chat, ordered by most recent first.
        list():
            Fetches avatar data, serializes messages, and returns paginated or full response.
    """
    serializer_class = MessageSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = ChatMessageCursorPagination

    def get_queryset(self):
        """
        Returns queryset of messages filtered by:
            - chat_id from URL kwargs.
            - chat belonging to the current authenticated user.
            
        Orders messages by most recent human_message_timestamp first.
        """
        chat_id = self.kwargs.get('chat_id')
        activity_logger.info("Fetching messages for chat %s by user %s", chat_id, self.request.user.id)
        return Message.objects.filter(
            chat__chat_id=chat_id,
            chat__user=self.request.user
        ).order_by('-avatar_message_timestamp')

    def list(self, request, *args, **kwargs):
        """
        List messages for a specific chat.

        Steps:
            - Fetch chat by chat_id.
            - Serialize avatar data.
            - Fetch and paginate messages.
            - Serialize paginated or full data.
            - Build final response with avatar and custom message.
        
        returns:
            - 200 OK with paginated messages and avatar data.
            - 404 Not Found if chat does not exist.
        """
        chat_id = self.kwargs.get('chat_id')
        activity_logger.info("User %s requesting messages for chat %s", request.user.id, chat_id)

        # Fetch chat and ensure it belongs to the current user
        try:
            chat = Chat.objects.get(chat_id=chat_id, user=request.user)
        except Chat.DoesNotExist:
            raise NotFound(detail="Chat not found.")

        # Serialize avatar data (with request context for absolute URLs)
        avatar_data = AvatarSerializer(
            chat.avatar, context={"request": request}).data

        # Fetch and paginate messages
        queryset = self.get_queryset()
        page = self.paginate_queryset(queryset)

        # Serialize paginated or full data
        serializer = self.get_serializer(
            page if page is not None else queryset,
            many=True,
            context={"request": request}
        )

        # Build final response
        if page is not None:
            # If paginated, add avatar and custom message outside "results"
            paginated_data = self.get_paginated_response(serializer.data).data
            paginated_data["avatar"] = avatar_data
            paginated_data["message"] = messages.MESSAGE_FETCH_SUCCESS
            activity_logger.info("User %s fetched paginated messages for chat %s", request.user.id, chat_id)
            return Response(paginated_data, status=status.HTTP_200_OK)
        else:
            # Non-paginated fallback (usually won't happen with cursor pagination)
            activity_logger.info("User %s fetched all messages for chat %s", request.user.id, chat_id)
            return Response({
                "avatar": avatar_data,
                "message": messages.MESSAGE_FETCH_SUCCESS,
                "messages": serializer.data
            }, status=status.HTTP_200_OK)


class AttachmentUploadView(generics.CreateAPIView):
    """
    AttachmentUploadView
    Handles uploading attachments (media files) to a specific chat.

    apis:
        - create: domain/chat/chats/<uuid:chat_id>/upload-attachment/

    Features:
        - Requires user to be authenticated.
        - Validates chat ownership before allowing upload.
        - Creates a new message of type 'media' for the attachment.
        - Returns serialized attachment data in the response.

    methods:
        create():
            - Validates chat ownership.
            - Creates a new message of type 'media'.
            - Validates and saves the attachment.
            - Updates chat's last_message field.
    
    - Returns custom success message with message ID and type.
    """
    permission_classes = [IsAuthenticated]
    serializer_class = AttachmentUploadSerializer

    def create(self, request, *args, **kwargs):
        """
        Create a new attachment for a chat.

        Steps:
            - Get chat_id from URL kwargs.
            - Validate chat ownership.
            - Create a new blank message of type 'media'.
            - Validate and save the attachment.
            - Update chat's last_message field.
            - Return success response with attachment data.

        returns:
            - 201 Created with attachment data if successful.
            - 404 Not Found if chat does not exist or user does not have permission.
        """
        chat_id = self.kwargs.get('chat_id')
        activity_logger.info("User %s uploading attachment to chat %s", request.user.id, chat_id)

        # Check chat belongs to user
        try:
            activity_logger.info("Validating chat %s for user %s", chat_id, request.user.id)
            chat = Chat.objects.get(chat_id=chat_id, user=request.user)
            activity_logger.info("Chat %s validated for user %s", chat_id, request.user.id)
        except Chat.DoesNotExist:
            activity_logger.info("Chat %s not found or access denied for user %s", chat_id, request.user.id)
            raise NotFound(
                detail="Chat not found or you do not have permission.")

        # Create blank message
        new_message = Message.objects.create(
            chat=chat,
            message_type='media'
        )

        # Add attachment
        data = request.data.copy()
        data['chat'] = str(chat.chat_id)
        serializer = self.get_serializer(
            data=data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        attachment = serializer.save(message=new_message)
        activity_logger.info("Attachment %s uploaded in message %s by user %s", attachment.id, new_message.id, request.user.id)

        # Update chat.last_message
        chat.last_message = new_message
        chat.save()
        activity_logger.info("Updated last_message for chat %s to message %s", chat_id, new_message.id)

        # Return flat response (⚠️ don’t call success_response here!)
        return Response({
            "message": messages.ATTACHMENT_UPLOAD_SUCCESS,
            "message_id": str(new_message.id),
            "message_type": new_message.message_type,
            "attachment": AttachmentSerializer(attachment).data
        }, status=status.HTTP_201_CREATED)


class GenerateMessageImageView(APIView):
    """
    POST endpoint to generate an image for a specific message attachment.
    Expects message_id in the URL (attachment auto-detected).
    Handles nudity guard, subscription/tokens validation, 
    and webhook-based async image generation.
    """

    permission_classes = [IsAuthenticated]

    # --------------------------
    # Helper: AI Prompt Generator
    # --------------------------
    def generate_ai_prompt(self, full_prompt_text):
        try:
            activity_logger.info(f"💬 CHAT PROMPT INPUT: {full_prompt_text}")

            system_prompt = (
                "You are an expert AI image prompt engineer for photorealistic human generation, optimized for Alpha-VLLM/Lumina-Image-2.0. "
                "CRITICAL: Always explicitly specify gender as 'male' or 'female' - never use ambiguous terms like 'person' or 'individual'. "
                "Infer gender from persona type: 'Girlfriend' → female, 'Boyfriend' → male. "
                "If the user specifies a gender, that overrides any implied gender. "
                "Always use strong gender indicators: 'beautiful woman', 'handsome man', 'feminine features', 'masculine features'. "
                "Include detailed attributes such as age, ethnicity, face shape, hairstyle, tattoos, clothing, accessories, mood, pose, and environment. "
                "Prioritize user-provided attributes over defaults. "
                "When unspecified, infer natural, context-appropriate traits for the persona. "
                "Ensure all descriptions are photorealistic, emotionally engaging, modest, and natural — never sexual or explicit. "
                "Use specific gender-appropriate descriptors: 'elegant woman', 'charming man', 'graceful female', 'confident male'."
            )

            activity_logger.info(f"🤖 CHAT SYSTEM PROMPT: {system_prompt}")

            # ✅ Correct API call (parentheses fixed)
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": full_prompt_text},
                ],
                temperature=0.7,
            )

            optimized_prompt = response.choices[0].message.content.strip()
            activity_logger.info(f"✨ CHAT OPTIMIZED PROMPT: {optimized_prompt}")
            return optimized_prompt

        except Exception:
            activity_logger.error("Error generating AI prompt", exc_info=True)
            return "Create a realistic, full-body photo of a clothed human with natural lighting."

    # --------------------------
    # Main POST handler
    # --------------------------
    @has_active_subscription_and_tokens(min_tokens=2)
    def post(self, request, message_id):
        activity_logger.info(f"🎨 Starting image generation for message {message_id}")

        # 1️⃣ Validate message & ownership
        message = get_object_or_404(Message, id=message_id)
        chat = message.chat
        user = request.user

        if chat.user != user:
            activity_logger.warning(f"User {user.id} tried to access chat {chat.chat_id} not owned by them.")
            return Response(
                {"message": "You are not authorized to generate images for this message."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # 2️⃣ Validate attachment existence (use the latest placeholder)
        attachment = Attachment.objects.filter(message=message).order_by("-created_at").first()
        if not attachment:
            activity_logger.warning(f"Attachment not found for message {message_id}.")
            return Response(
                {"message": "Attachment not found for this message."},
                status=status.HTTP_404_NOT_FOUND,
            )

        # 3️⃣ Validate nudity / content
        user_prompt = message.human_message or ""
        allowed, reason = is_prompt_allowed(user_prompt)
        if not allowed:
            activity_logger.warning(f"NudityGuard blocked image generation for message {message_id}: {reason}")

            message.avatar_message = "🚫 Image request not allowed"
            message.save(update_fields=["avatar_message"])

            # Refund tokens since generation blocked
            user.update_used_tokens(-2)

            return Response(
                {
                    "message": message.avatar_message,
                    "status": "blocked",
                    "reason": reason,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 4️⃣ Generate file path for saving (re-use placeholder or create new)
        target_path = f"chatroom_message_Attachment_uploads/{chat.chat_id}/generated_{attachment.id}.jpg"
        activity_logger.info(f"Generated target path for attachment {attachment.id}: {target_path}")
        if attachment.file:
            attachment.file.name = target_path
            attachment.save(update_fields=["file"])

        # 5️⃣ Build AI prompt based on avatar traits
        avatar = chat.avatar
        persona_type = getattr(avatar.persona_type, "label", "Companion")

        # Get avatar categories from serializer
        from personas.serializers import AvatarReadSerializer
        data = AvatarReadSerializer(avatar, context={"request": request}).data
        categories = {
            c["label"]: [o["label"] for o in c.get("options", [])]
            for c in data.get("categories", [])
        }

        # Determine gender description
        is_female, gender_desc = get_gender_from_persona_type(persona_type)

        # Helper to safely get trait values
        def get_trait(key):
            return ", ".join(categories.get(key, []))

        # Define gender-specific terms
        if is_female:
            role_desc = "beautiful woman"
            vibe = "deeply personal 'girlfriend' vibe"
            body_accent = "tastefully accentuates her curves and highlights appealing body features and it should be revealing the body parts that makes horny"
            pronoun_she = "She"
            pronoun_her = "her"
            body_specifics = "The skin should not be plastic or waxy skin and it should have slender body with big tight bosom."
        else:
            role_desc = "handsome man"
            vibe = "deeply personal 'boyfriend' vibe"
            body_accent = "tastefully accentuates his physique and highlights appealing body features and it should be revealing the body parts that makes him look hot"
            pronoun_she = "He"
            pronoun_her = "his"
            body_specifics = "The skin should not be plastic or waxy skin and it should have a lean, muscular body."

        # Build gender-specific prompt parts
        if is_female:
            specific_traits = [
                f"in {get_trait('Hair Color')}" if get_trait('Hair Color') else "",
                f"and {get_trait('Tattoos')} visible tattoos," if get_trait('Tattoos') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front but showing {get_trait('Photo Style')} to make {pronoun_her} look more seductive and luscious."
        else:
            specific_traits = [
                f"with {get_trait('Facial Hair')}," if get_trait('Facial Hair') else "",
                f"and {get_trait('Body Hair')}." if get_trait('Body Hair') else "",
                f"He has {get_trait('Abs Definition')} abs." if get_trait('Abs Definition') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front to make {pronoun_her} look more seductive and luscious."

        # Build the base prompt
        prompt_parts = [
            f"A photorealistic image of a {role_desc}",
            f"around {get_trait('Age')} years old," if get_trait('Age') else "",
            f"with {get_trait('Face Style')} facial features," if get_trait('Face Style') else "",
            f"{get_trait('Ethnicity')} ethnicity," if get_trait('Ethnicity') else "",
            f"and an {get_trait('Body Type')} body type." if get_trait('Body Type') else "",
            "The body type must be seductive and provocative.",
            f"{pronoun_she} has {get_trait('Hair')} styled hair" if get_trait('Hair') else ""
        ] + specific_traits + [
            f"wearing a {get_trait('Cloth')} outfit that {body_accent}." if get_trait('Cloth') else "",
            f"{pronoun_she} poses {get_trait('Character')}" if get_trait('Character') else "",
            f"with sexy, and alluring aura, having a playful, lustful, hot and intimate expression that evokes a {vibe}.",
            seductive_pose_line,
            "with clear and realistic details.",
            "The background is sharply focused showing authentic textures and environmental elements with less bokeh, having natural lighting, balanced exposure and true skin tone lighting.",
            body_specifics,
            "The image looks completely lifelike, natural, and enticing."
        ]

        # Join the parts into a single base prompt
        base_prompt = " ".join(part for part in prompt_parts if part).replace(" ,", ",").replace(" .", ".").strip()

        # 6️⃣ Select a random pose
        activity_logger.info(f"Selecting pose for chat message image generation")
        if is_female:
            selected_pose = random.choice(GIRLS_POSES)
        else:
            selected_pose = random.choice(BOYS_POSES)

        # Build final prompt with pose
        final_prompt = f"{base_prompt} {pronoun_she} poses {selected_pose}"

        activity_logger.info(f"💬 Final chat prompt: {final_prompt}")
        print(f"Chat message image prompt: {final_prompt}")

        # 7️⃣ Start webhook-based async generation
        activity_logger.info(f"🪄 Starting webhook-based image generation for message {message_id}, attachment {attachment.id}")

        job = start_image_generation_with_webhook(
            avatar=avatar,
            prompt=final_prompt,
            target_path=target_path,
            user=user,
            mode="chat_message",
            attachment=attachment,
        )

        if not job:
            activity_logger.error(f"❌ Failed to start image generation job for message {message_id}")
            return Response(
                {"message": "Image generation failed to start."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        activity_logger.info(f"Marked attachment {attachment.id} as pending for message {message_id}")
        
        message = attachment.message
        channel_layer = get_channel_layer()
        async_to_sync(channel_layer.group_send)(
            f"chat_{message.chat.chat_id}",
            {
                "type": "handle_image_generation_complete",
                "message_id": str(message.id),
                "attachment_url": f"{settings.BE_DOMAIN}{attachment.file.url}",
                "status": "pending",
                "is_dummy": "static/" in attachment.file.name,
                "attachment_id": str(attachment.id),
                "human_message": None,
                "human_message_timestamp": message.human_message_timestamp.isoformat(),
                "avatar_message_timestamp": message.avatar_message_timestamp.isoformat(),
            }
        )

        # 8️⃣ Return success response (WebSocket will handle completion)
        return Response(
            {
                "message": "Image generation started successfully.",
                "message_id": str(message.id),
                "attachment_id": str(attachment.id),
                "status": "pending",
                "optimized_prompt": final_prompt,
            },
            status=status.HTTP_200_OK,
        )


class GenerateMessageImageNoTokensView(APIView):
    """
    POST endpoint to generate an image for a specific message attachment (no token checks).
    Expects message_id in the URL (attachment auto-detected).
    Handles nudity guard and webhook-based async image generation.
    """

    permission_classes = [IsAuthenticated]

    # --------------------------
    # Main POST handler (NO token checks/deductions)
    # --------------------------
    def post(self, request, message_id):
        activity_logger.info(f"🎨 Starting image generation (no-token) for message {message_id}")

        # 1️⃣ Validate message & ownership
        message = get_object_or_404(Message, id=message_id)
        chat = message.chat
        user = request.user

        if chat.user != user:
            activity_logger.warning(f"User {user.id} tried to access chat {chat.chat_id} not owned by them.")
            return Response(
                {"message": "You are not authorized to generate images for this message."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # 2️⃣ Validate attachment existence (use the latest placeholder)
        attachment = Attachment.objects.filter(message=message).order_by("-created_at").first()
        if not attachment:
            activity_logger.warning(f"Attachment not found for message {message_id}.")
            return Response(
                {"message": "Attachment not found for this message."},
                status=status.HTTP_404_NOT_FOUND,
            )

        # 3️⃣ Validate nudity / content (no token refund logic here)
        user_prompt = message.human_message or ""
        allowed, reason = is_prompt_allowed(user_prompt)
        if not allowed:
            activity_logger.warning(f"NudityGuard blocked image generation for message {message_id}: {reason}")

            message.avatar_message = "🚫 Image request not allowed"
            message.save(update_fields=["avatar_message"])

            return Response(
                {
                    "message": message.avatar_message,
                    "status": "blocked",
                    "reason": reason,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 4️⃣ Generate file path for saving (re-use placeholder or create new)
        target_path = f"chatroom_message_Attachment_uploads/{chat.chat_id}/generated_{attachment.id}.jpg"
        activity_logger.info(f"Generated target path for attachment {attachment.id}: {target_path}")
        if attachment.file:
            attachment.file.name = target_path
            attachment.save(update_fields=["file"])

        # 5️⃣ Build AI prompt based on avatar traits
        avatar = chat.avatar
        persona_type = getattr(avatar.persona_type, "label", "Companion")

        # Get avatar categories from serializer
        from personas.serializers import AvatarReadSerializer
        data = AvatarReadSerializer(avatar, context={"request": request}).data
        categories = {
            c["label"]: [o["label"] for o in c.get("options", [])]
            for c in data.get("categories", [])
        }

        # Determine gender description
        is_female, gender_desc = get_gender_from_persona_type(persona_type)

        # Helper to safely get trait values
        def get_trait(key):
            return ", ".join(categories.get(key, []))

        # Define gender-specific terms
        if is_female:
            role_desc = "beautiful woman"
            vibe = "deeply personal 'girlfriend' vibe"
            body_accent = "tastefully accentuates her curves and highlights appealing body features and it should be revealing the body parts that makes horny"
            pronoun_she = "She"
            pronoun_her = "her"
            body_specifics = "The skin should not be plastic or waxy skin and it should have slender body with big tight bosom."
        else:
            role_desc = "handsome man"
            vibe = "deeply personal 'boyfriend' vibe"
            body_accent = "tastefully accentuates his physique and highlights appealing body features and it should be revealing the body parts that makes him look hot"
            pronoun_she = "He"
            pronoun_her = "his"
            body_specifics = "The skin should not be plastic or waxy skin and it should have a lean, muscular body."

        # Build gender-specific prompt parts
        if is_female:
            specific_traits = [
                f"in {get_trait('Hair Color')}" if get_trait('Hair Color') else "",
                f"and {get_trait('Tattoos')} visible tattoos," if get_trait('Tattoos') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front but showing {get_trait('Photo Style')} to make {pronoun_her} look more seductive and luscious."
        else:
            specific_traits = [
                f"with {get_trait('Facial Hair')}," if get_trait('Facial Hair') else "",
                f"and {get_trait('Body Hair')}." if get_trait('Body Hair') else "",
                f"He has {get_trait('Abs Definition')} abs." if get_trait('Abs Definition') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front to make {pronoun_her} look more seductive and luscious."

        # Build the base prompt
        prompt_parts = [
            f"A photorealistic image of a {role_desc}",
            f"around {get_trait('Age')} years old," if get_trait('Age') else "",
            f"with {get_trait('Face Style')} facial features," if get_trait('Face Style') else "",
            f"{get_trait('Ethnicity')} ethnicity," if get_trait('Ethnicity') else "",
            f"and an {get_trait('Body Type')} body type." if get_trait('Body Type') else "",
            "The body type must be seductive and provocative.",
            f"{pronoun_she} has {get_trait('Hair')} styled hair" if get_trait('Hair') else ""
        ] + specific_traits + [
            f"wearing a {get_trait('Cloth')} outfit that {body_accent}." if get_trait('Cloth') else "",
            f"{pronoun_she} poses {get_trait('Character')}" if get_trait('Character') else "",
            f"with sexy, and alluring aura, having a playful, lustful, hot and intimate expression that evokes a {vibe}.",
            seductive_pose_line,
        ]

        # Add user request context if provided
        if user_prompt.strip():
            prompt_parts.append(
                f"User request context: '{user_prompt}'. "
                f"Override rule: if the user specifies clothing, hair, tattoos, mood, background/setting, age, ethnicity, body type, or face style, "
                f"use the user's description for that attribute. For all other attributes not mentioned by the user, use the avatar's traits."
            )

        prompt_parts.extend([
            "with clear and realistic details.",
            "The background is sharply focused showing authentic textures and environmental elements with less bokeh, having natural lighting, balanced exposure and true skin tone lighting.",
            body_specifics,
            "The image looks completely lifelike, natural, and enticing."
        ])

        # Join the parts into a single base prompt
        base_prompt = " ".join(part for part in prompt_parts if part).replace(" ,", ",").replace(" .", ".").strip()

        # 6️⃣ Select a random pose
        activity_logger.info(f"Selecting pose for chat message (no-token) image generation")
        if is_female:
            selected_pose = random.choice(GIRLS_POSES)
        else:
            selected_pose = random.choice(BOYS_POSES)

        # Build final prompt with pose
        final_prompt = f"{base_prompt} {pronoun_she} poses {selected_pose}"

        activity_logger.info(f"💬 Final chat (no-token) prompt: {final_prompt}")
        print(f"Chat message (no-token) image prompt: {final_prompt}")

        # 6️⃣ Start webhook-based async generation
        activity_logger.info(f"🪄 Starting webhook-based image generation (no-token) for message {message_id}, attachment {attachment.id}")

        job = start_image_generation_with_webhook(
            avatar=avatar,
            prompt=final_prompt,
            target_path=target_path,
            user=user,
            mode="chat_message",
            attachment=attachment,
        )

        if not job:
            activity_logger.error(f"❌ Failed to start image generation job for message {message_id}")
            return Response(
                {"message": "Image generation failed to start."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        activity_logger.info(f"Marked attachment {attachment.id} as pending for message {message_id}")

        # Notify via WebSocket
        message = attachment.message
        channel_layer = get_channel_layer()
        async_to_sync(channel_layer.group_send)(
            f"chat_{message.chat.chat_id}",
            {
                "type": "handle_image_generation_complete",
                "message_id": str(message.id),
                "attachment_url": f"{settings.BE_DOMAIN}{attachment.file.url}",
                "status": "pending",
                "is_dummy": "static/" in attachment.file.name,
                "attachment_id": str(attachment.id),
                "human_message": None,
                "human_message_timestamp": message.human_message_timestamp.isoformat() if message.human_message_timestamp else None,
                "avatar_message_timestamp": message.avatar_message_timestamp.isoformat() if message.avatar_message_timestamp else None,
            }
        )

        # 8️⃣ Return success response (WebSocket will handle completion)
        return Response(
            {
                "message": "Image generation started successfully (no-token).",
                "message_id": str(message.id),
                "attachment_id": str(attachment.id),
                "status": "pending",
                "optimized_prompt": final_prompt,
            },
            status=status.HTTP_200_OK,
        )