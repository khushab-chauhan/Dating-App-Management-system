import asyncio
import json
import logging
import os
import random
import uuid
from datetime import datetime
from urllib.parse import parse_qs

import httpx
import pycountry
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from openai import OpenAI
from rest_framework_simplejwt.tokens import AccessToken

from account.models import User
from account.utils import send_push_notification
from backend import messages
from backend.decorators import has_active_subscription_chat
from backend.decorators import has_sufficient_tokens_image_generation
from chat.enum import AttachmentType
from chat.models import Chat
from chat.nudity_guard import is_prompt_allowed
from chat.prompt import CHAT_PROMPT
from personas.image_generation import start_image_generation_with_webhook
from personas.models import Avatar
from personas.serializers import AvatarChatPromptSerializer
from personas.management.commands.create_avatars import BOYS_POSES, GIRLS_POSES
from .models import Attachment
from .models import Chat
from .models import Message

activity_logger = logging.getLogger(__name__)
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL")
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), base_url=OPENAI_BASE_URL if OPENAI_BASE_URL else None)

def get_chat_model():
    model = os.getenv("CHAT_MODEL", "gpt-4o-mini")
    base_url = os.getenv("OPENAI_BASE_URL", "")
    # Auto-map unsupported/deprecated Groq models to active working Groq models
    if "groq.com" in base_url:
        if "llama-3.3" in model or "gpt-4o" in model or not model:
            return "qwen/qwen3.8-27b"
    return model

CHAT_MODEL = get_chat_model()

class ImageGenerationConsumer(AsyncWebsocketConsumer):
    """
    WebSocket consumer for real-time image generation functionality.
    Handles user authentication, avatar selection, image generation requests,
    and real-time status updates via webhook callbacks.
    
    URL Pattern: ws/image-generation/<avatar_id>/?token=<jwt_token>
    """

    async def connect(self):
        self.user = None
        self.user_id = None
        self.avatar_id = None
        self.avatar = None

        # --- Extract avatar_id from URL ---
        try:
            self.avatar_id = self.scope["url_route"]["kwargs"].get("avatar_id")
            
            if not self.avatar_id:
                activity_logger.error("No avatar_id provided in URL.")
                await self.close(code=4000)  # Bad Request
                return
                
        except Exception as e:
            activity_logger.error(f"Failed to extract URL parameters: {e}")
            await self.close(code=4000)
            return

        # --- Get JWT token from query parameters ---
        token = await self.get_token_from_query()
        if not token:
            activity_logger.error("No token provided in query parameters.")
            await self.close(code=4001)  # Unauthorized
            return

        # --- Authenticate user from token ---
        self.user = await self.get_user_from_token(token)
        if not self.user or not getattr(self.user, "is_authenticated", False):
            activity_logger.error("User authentication failed.")
            await self.close(code=4001)  # Unauthorized
            return

        self.user_id = self.user.id

        # --- Fetch and validate avatar ---
        self.avatar = await self.get_avatar_by_id(self.avatar_id)
        if not self.avatar:
            activity_logger.error(f"Avatar with ID {self.avatar_id} not found.")
            await self.close(code=4004)  # Not Found
            return

        # --- Join user-specific group and accept connection ---
        await self.join_groups()
        await self.accept()
        await self.mark_user_online()

        activity_logger.info(f"User {self.user_id} connected to image generation for avatar {self.avatar_id}")

    async def disconnect(self, close_code):
        """Handle WebSocket disconnection"""
        await self.mark_user_offline()
        activity_logger.info(f"User {getattr(self, 'user_id', None)} disconnected from image generation")
        
        if hasattr(self, "user_group_name"):
            await self.channel_layer.group_discard(
                self.user_group_name, self.channel_name
            )
        if hasattr(self, "global_image_group_name"):
            await self.channel_layer.group_discard(
                self.global_image_group_name, self.channel_name
            )


    async def image_generation_update(self, event):
        activity_logger.info(f"[WS] Received event in consumer: {event}")
        await self.send(text_data=json.dumps({
            "action": "update",
            "avatar_id": str(self.avatar_id),
            "job_id": event.get("job_id"),
            "status": event.get("status"),
            "image_url": event.get("image_url"),
            "image_id": event.get("image_id"),
            "is_dummy": event.get("is_dummy"),
            "error_message": event.get("error_message"),
            "timestamp": timezone.now().isoformat()
        }))


    # ----------------------------
    # Helper Methods
    # ----------------------------
    
    async def join_groups(self):
        """Join WebSocket groups for real-time updates"""
        self.user_group_name = f"user_images_{self.user_id}"
        self.global_image_group_name = f"image_generation_global"
        
        activity_logger.info(f"Joining groups: {self.user_group_name}, {self.global_image_group_name}")
        await self.channel_layer.group_add(self.user_group_name, self.channel_name)
        await self.channel_layer.group_add(self.global_image_group_name, self.channel_name)

    async def get_token_from_query(self):
        """Extract JWT token from query parameters"""
        parsed_qs = parse_qs(self.scope.get("query_string", b"").decode())
        token_list = parsed_qs.get("token")
        activity_logger.info(f"Extracted token from query: {token_list}")
        return token_list[0] if token_list else None



    # ----------------------------
    # Database Operations
    # ----------------------------

    @database_sync_to_async
    def get_user_from_token(self, token):
        """Get user from JWT token"""
        try:
            access_token = AccessToken(token)
            user_id = access_token["user_id"]
            activity_logger.info(f"Authenticated user ID from token: {user_id}")
            return User.objects.get(id=user_id)
        except Exception:
            activity_logger.error("Failed to authenticate user from token.")
            return None

    @database_sync_to_async
    def get_avatar_by_id(self, avatar_id):
        """Get avatar by ID"""
        try:
            activity_logger.info(f"Fetching avatar with ID: {avatar_id}")
            return Avatar.objects.get(id=avatar_id)
        except Avatar.DoesNotExist:
            activity_logger.error(f"Avatar with ID {avatar_id} does not exist.")
            return None


    @database_sync_to_async
    def mark_user_online(self):
        """Mark user as online"""
        activity_logger.info(f"Marking user {self.user_id} as online.")
        cache.set(f"image_gen_user_{self.user_id}_online", True, timeout=3600)

    @database_sync_to_async
    def mark_user_offline(self):
        """Mark user as offline"""
        activity_logger.info(f"Marking user {self.user_id} as offline.")
        cache.set(f"image_gen_user_{self.user_id}_online", False, timeout=3600)

    @database_sync_to_async
    def is_user_online(self):
        """Check if user is online"""
        activity_logger.info(f"Checking online status for user {self.user_id}.")
        return cache.get(f"image_gen_user_{self.user_id}_online", False)


class ChatConsumer(AsyncWebsocketConsumer):
    """
    - WebSocket consumer for real-time chat functionality.
      Handles user authentication, chat message processing, AI response generation,
      and image generation for avatars.
    """

    async def connect(self):
        self.avatar_persona_type = None
        self.avatar_categories = None
        self.avatar_formatted_traits = None
        self.avatar_name = None
        self.chat_id = None
        self.chat = None
        self.history = None
        self.avatar_last_message = None
        self.system_warning_phrases = [
            "You do not have an active subscription. Please subscribe to continue generating images! 📸",
            "I'd love to create an image for you, but you need at least 2 tokens.",
            "You do not have an active subscription. Please subscribe to continue chatting with me! 😊",
            "__GENERATE_IMAGE__",
            # --- Fallback / error messages that should never be fed back to the LLM ---
            "I'm sorry, something went wrong while processing your message.",
            "I'm sorry, something went wrong while generating the image prompt.",
            "something went wrong",
        ]

        # --- Extract chat_id from URL ---
        raw_chat_id = self.scope["url_route"]["kwargs"].get("chat_id")
        try:
            activity_logger.info(f"Extracted chat_id from URL: {raw_chat_id}")
            self.chat_id = str(uuid.UUID(raw_chat_id))
        except ValueError:
            activity_logger.error(f"Invalid chat_id format: {raw_chat_id}")
            await self.close()
            return

        # --- Get JWT token ---
        token = await self.get_token_from_query()
        if not token:
            activity_logger.error("No token provided in query parameters.")
            await self.close()
            return

        # -- authenticate user from token ---
        self.user = await self.get_user_from_token(token)
        if not self.user or not getattr(self.user, "is_authenticated", False):
            activity_logger.error("User authentication failed.")
            await self.close()
            return

        self.user_id = self.user.id

        # --- Fetch chat by ID and validate ownership ---
        chat = await self.get_chat_by_id(self.chat_id)
        self.chat = chat
        if not chat or chat.user_id != self.user_id:
            activity_logger.error(f"Chat with ID {self.chat_id} not found or access denied.")
            await self.close()
            return
            
        self.avatar_last_message = await self.get_last_avatar_message(chat)

        # --- Update chat.country from client IP ---
        ip_address = self.scope.get("client")[0]  # ("IP", port)
        country = await self.get_country_from_ip(ip_address)
        if country and chat.country != country:
            await self.update_chat_country(chat, country)

        self.chat_id = str(chat.chat_id)

        # --- Join groups and accept connection ---
        await self.join_chat_groups()
        await self.accept()
        await self.mark_user_online()

        # 🟢 ✅ Immediately send user subscription + free message flags
        user_status = await self.get_user_chat_status()
        await self.send(text_data=json.dumps({
            "action": "user_status",
            "message": "Connection established",
            **user_status
        }))
        activity_logger.info(
            f"[CONNECTED] Sent user_status event to user {self.user_id}: {user_status}"
        )

        # ✅ Decide if AI should start
        should_start = await self.should_ai_start_conversation()
        if should_start:
            themes = await self.get_active_themes()

            starter_message = await self.generate_theme_based_starter(
                avatar_name=self.avatar_name or "Avatar",
                persona_type=self.avatar_persona_type or "Companion",
                traits=self.avatar_formatted_traits or "",
                themes=themes,
            )
            avatar_message = await self.create_avatar_only_message(starter_message)

            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    "type": "chat_message",
                    "action": "create",
                    "message": avatar_message["avatar_message"],
                    "message_id": str(avatar_message["id"]),
                    "timestamp": avatar_message["avatar_message_timestamp"],
                    "message_type": "avatar_message",
                    "attachments": [],
                    "chat_message_type": "text",
                },
            )
            
        activity_logger.info(f"User {getattr(self, 'user_id', None)} connected for chat {getattr(self, 'chat_id', None)}")

    async def disconnect(self, close_code):
        if hasattr(self, "user_id") and hasattr(self, "chat_id"):
            await self.mark_user_offline()
            activity_logger.info(
                f"User {self.user_id} disconnected from chat {self.chat_id}; set offline."
            )
        else:
            activity_logger.info("Disconnect called before user_id/chat_id were set.")

        if hasattr(self, "room_group_name"):
            await self.channel_layer.group_discard(
                self.room_group_name, self.channel_name
            )
        if hasattr(self, "user_group_name"):
            await self.channel_layer.group_discard(
                self.user_group_name, self.channel_name
            )


    @has_active_subscription_chat
    async def handle_avatar_reply(self, saved_message, was_online_at_message_time):
        """
        Handle AI-generated avatar replies.
        This method is called after a human message is received.
        It retrieves the recent chat history, generates an AI response based on
        the chat history and avatar prompt, and saves the AI-generated message.
        If the AI response indicates an image generation request, it creates a
        placeholder attachment and starts the image generation process in a
        background thread. If the user was online when the message was sent but
        went offline during AI generation, it sends a push notification to the
        user with the AI-generated message or image.

        Args:
            saved_message (dict): The saved message object containing the human message.
            was_online_at_message_time (bool): Indicates if the user was online when the message was sent.

        Raises:
            None

        This method ensures that the AI-generated responses are handled correctly,
        including sending notifications and managing image generation requests.
        """
        
        history = await self.get_recent_chat_history(limit=20) # Get recent chat history for AI context
        avatar_prompt = await self.get_avatar_prompt(saved_message) # Generate the avatar's system prompt
        history.insert(0, {"role": "system", "content": avatar_prompt}) # Insert system prompt at the start of history
        ai_reply = await self.generate_ai_response(history) # Generate AI response based on chat history

        activity_logger.info(f"AI response generated for message {saved_message['id']}: {ai_reply}")
        avatar_message = await self.save_avatar_message(saved_message["id"], ai_reply) # Save AI-generated message

        # 🔄 Check if user went offline during AI generation
        is_still_online = await self.is_user_online()
        should_notify = was_online_at_message_time and not is_still_online
        if should_notify:
            activity_logger.info(f"User {self.user_id} went offline during AI generation; sending notification.")
            await self.send_push_notification_to_user(avatar_message)

        if ai_reply == "__GENERATE_IMAGE__":
            activity_logger.info(f"AI response indicates image generation request for message {saved_message['id']}")
            attachment, path = await self.create_placeholder_attachment(
                saved_message["instance"]
            )
            activity_logger.info(f"Created placeholder attachment {attachment.id} for image generation.")
            # Store the attachment info for webhook callback
            await self.store_pending_image_info(
                str(saved_message["instance"].id), 
                attachment.id,
                path
            )
            activity_logger.info(f"Stored pending image info for message {saved_message['instance'].id} and attachment {attachment.id}")
            response_data_v1 = {
                    "type": "chat_message",
                    "action": "create",
                    "message": "__GENERATE_IMAGE__",
                    "message_id": str(saved_message["instance"].id),
                    "timestamp": saved_message["instance"].created_at.isoformat(),
                    "message_type": "avatar_message",
                    "attachments": f"{settings.BE_DOMAIN}{attachment.file.url}",
                    "attachment_id": str(attachment.id),
                    "status": "pending",
                    "chat_message_type": "image",
                }
            response_data_v1.update(await self.get_user_chat_status())
            await self.channel_layer.group_send(self.room_group_name, response_data_v1)

            response_data_v2 = response_data_v1.copy()
            response_data_v2["type"] = "chat_message_v2"
            await self.channel_layer.group_send(self.room_group_name, response_data_v2)

            activity_logger.info(f"Starting image generation task for attachment {attachment.id}")
            asyncio.create_task(self.start_image_generation(attachment, path))
            return

        if is_still_online:
            activity_logger.info(f"User {self.user_id} is still online; sending AI message in real-time.")
            response_data_v1 = {
                    "type": "chat_message",
                    "action": "create",
                    "message": avatar_message["avatar_message"],
                    "message_id": str(avatar_message["id"]),
                    "timestamp": avatar_message["avatar_message_timestamp"],
                    "message_type": "avatar_message",
                    "attachments": [],
                    "chat_message_type": "text",
                }
            response_data_v1.update(await self.get_user_chat_status())
            await self.channel_layer.group_send(self.room_group_name, response_data_v1)

            response_data_v2 = response_data_v1.copy()
            response_data_v2["type"] = "chat_message_v2"
            await self.channel_layer.group_send(self.room_group_name, response_data_v2)

    async def handle_image_generation_complete(self, event):
        """
        Handle webhook callback when image generation is complete.
        This method is called from the webhook view via channel layer.
        """
        message_id = event.get("message_id")
        attachment_url = event.get("attachment_url")
        status = event.get("status", "completed")
        attachment_id = event.get("attachment_id")
        is_dummy = event.get("is_dummy", False)
        human_message = event.get("human_message", "")
        human_message_timestamp = event.get("human_message_timestamp", "")
        avatar_message_timestamp = event.get("avatar_message_timestamp", "")
        
        # Update the attachment's job status
        await self.update_attachment_job_status(attachment_id, status)
        activity_logger.info(f"Updated attachment {attachment_id} job status to {status}")

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "chat_message_v2",
                "action": "update",
                "message": "__GENERATE_IMAGE__",
                "message_id": message_id,
                "timestamp": timezone.now().isoformat(),
                "message_type": "avatar_message",
                "chat_message_type": "image",
                "attachments": attachment_url,
                "attachment_id": str(attachment_id),  # ADD THIS LINE
                "status": status,
                "is_dummy": is_dummy,
                "human_message": human_message,
                "human_message_timestamp": human_message_timestamp,
                "avatar_message_timestamp": avatar_message_timestamp,
            },
        )
        # Update the message with the final attachment URL
        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "chat_message",
                "action": "update",
                "message": "__GENERATE_IMAGE__",
                "message_id": message_id,
                "timestamp": timezone.now().isoformat(),
                "message_type": "avatar_message",
                "chat_message_type": "image",
                "attachments": attachment_url,
                "attachment_id": str(attachment_id),  # ADD THIS LINE
                "status": status,
                "is_dummy": is_dummy,
                "human_message": human_message,
                "human_message_timestamp": human_message_timestamp,
                "avatar_message_timestamp": avatar_message_timestamp,
            },
        )
        
        # Clean up the pending image info
        activity_logger.info(f"Cleaning up pending image info for message {message_id}")
        await self.cleanup_pending_image_info(message_id)
        
        # Send push notification if user is offline
        is_online = await self.is_user_online()
        if not is_online:
            activity_logger.info(f"User {self.user_id} is offline; sending image completion notification.")
            await self.send_image_completion_notification(message_id)
    
    async def receive(self, text_data):
        activity_logger.info(f"[RECEIVE] User {getattr(self, 'user_id', None)} in chat {getattr(self, 'chat_id', None)} received message: {text_data}")
        data = json.loads(text_data)
        message_text = data.get("message", "")
        message_type = data.get("message_type") or "text"
        message_id = data.get("message_id")
        attachments = data.get("attachments", [])

        if message_id:
            activity_logger.info(f"Updating existing message {message_id}")
            saved_message = await self.update_message(
                message_id, message_text, message_type
            )
            action = "update"
        else:
            activity_logger.info("Creating new message")
            saved_message = await self.save_message(message_text, message_type)
            action = "create"

        # Broadcast human message
        activity_logger.info(f"Broadcasting human message {saved_message['id']} to group {self.room_group_name}")
        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "chat_message",
                "action": action,
                "message": saved_message["human_message"],
                "message_id": str(saved_message["id"]),
                "timestamp": saved_message["human_message_timestamp"],
                "message_type": saved_message["message_type"],
                "attachments": attachments,
                "chat_message_type": "text",
            },
        )

        was_online_at_message_time = await self.is_user_online()

        # Kick off AI generation
        activity_logger.info(f"Starting AI response generation for message {saved_message['id']}")
        asyncio.create_task(
            self.handle_avatar_reply(saved_message, was_online_at_message_time)
        )

    @has_sufficient_tokens_image_generation(min_tokens=2)
    async def start_image_generation(self, attachment, path):
        allowed, reason = is_prompt_allowed(attachment.message.human_message)
        if not allowed:
            activity_logger.warning(
                f"NudityGuard blocked image request in chat {self.chat_id}: {reason}"
            )

            # Save system/AI reply
            avatar_message = await self.save_avatar_message(
                attachment.message.id,
                "🚫 Image request not allowed"
            )
            # Refund tokens
            await self._refund_user_tokens(2)  # ✅ or pull from settings if configurable

            # Broadcast to client
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    "type": "chat_message",
                    "action": "update",
                    "message": avatar_message["avatar_message"],
                    "message_id": str(avatar_message["id"]),
                    "timestamp": avatar_message["avatar_message_timestamp"],
                    "message_type": "avatar_message",
                    "attachments": [],
                    "status": "blocked",
                    "chat_message_type": "text",
                    "reason": reason,
                },
            )
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    "type": "chat_message_v2",
                    "action": "update",
                    "message": avatar_message["avatar_message"],
                    "message_id": str(avatar_message["id"]),
                    "timestamp": avatar_message["avatar_message_timestamp"],
                    "message_type": "avatar_message",
                    "attachments": [],
                    "status": "blocked",
                    "chat_message_type": "text",
                    "reason": reason,
                },
            )
            return

        # Helper to safely get trait values
        def get_trait(key):
            return ", ".join(self.avatar_categories.get(key, []))

        # Determine gender description
        from personas.utils import get_gender_from_persona_type
        is_female, _ = get_gender_from_persona_type(self.avatar_persona_type)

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
        
        if is_female:
            sekected_pose = random.choice(GIRLS_POSES)
        else:
            sekected_pose = random.choice(BOYS_POSES)

        final_prompt = f"{base_prompt} poses {sekected_pose}"

        # Generate optimized prompt - now using the new base_prompt
        activity_logger.info(f"Generating optimized prompt for image generation: {final_prompt}")


        # Start webhook image generation
        job = await self.start_webhook_image_generation(
            avatar=self.chat.avatar,
            prompt=final_prompt,
            target_path=path,
            user=self.user,
            mode="chat_message",
            attachment=attachment,
        )
        activity_logger.info(f"Image generation job started: {job}")

        if not job:
            activity_logger.error(f"Failed to start image generation for chat {self.chat_id}")
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    "type": "chat_message",
                    "action": "update",
                    "message": messages.IMAGE_GENERATION_FAILED,
                    "message_id": str(attachment.message.id),
                    "timestamp": attachment.message.created_at.isoformat(),
                    "message_type": "avatar_message",
                    "attachments": [],
                    "chat_message_type": "text",
                    "status": "failed",
                },
            )
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    "type": "chat_message_v2",
                    "action": "update",
                    "message": messages.IMAGE_GENERATION_FAILED,
                    "message_id": str(attachment.message.id),
                    "timestamp": attachment.message.created_at.isoformat(),
                    "message_type": "avatar_message",
                    "attachments": [],
                    "chat_message_type": "text",
                    "status": "failed",
                },
            )

    @database_sync_to_async
    def get_user_chat_status(self):
        """
        Return subscription and free message status for the current user,
        including a computed status flag:
        - 'subscribe_now' → No active subscription
        - 'insufficient_tokens' → Active subscription but no tokens
        - 'ok' → All good
        """
        user = User.objects.filter(id=self.user.id).first()
        if not user:
            return {
                "is_subscription_active": False,
                "is_free_message_over": True,
                "user_subscription_status": "subscribe_now",
                "current_tokens": 0,
                "required_tokens": 2,  # optional baseline
            }

        # Subscription status
        is_subscription_active = getattr(user, "isCurrentlyEnabledSubscription", False)

        # Free message count (or tokens)
        free_count = getattr(getattr(user, "setting", None), "free_message_count", 0)
        is_free_message_over = free_count <= 0

        # Token count
        user_tokens = getattr(user, "remaining_tokens", 0)

        # Decide status
        if not is_subscription_active:
            status = "subscribe_now"
        elif user_tokens <= 0:
            status = "insufficient_tokens"
        else:
            status = "subscribed"

        return {
            "is_subscription_active": bool(is_subscription_active),
            "is_free_message_over": bool(is_free_message_over),
            "user_subscription_status": status,
            "current_tokens": user_tokens,
            "required_tokens": 2,  # or configurable per your decorator logic
        }


    @database_sync_to_async
    def create_placeholder_attachment(self, msg):
        chat = Chat.objects.get(chat_id=self.chat_id)
        placeholder_filename = f"cover_{uuid.uuid4().hex}.jpg"
        
        # Create the relative path without 'media' prefix since Django adds it automatically
        relative_path = f"chatroom_message_Attachment_uploads/{chat.chat_id}/{placeholder_filename}"
        activity_logger.info(f"Creating placeholder attachment at {relative_path}")
        attachment = Attachment.objects.create(
            message=msg,
            chat=chat,
            file=relative_path,
            attachment_type=AttachmentType.IMAGE,
        )
        return attachment, relative_path

    async def chat_message(self, event):
        activity_logger.info(f"[CHAT MESSAGE] Event: {event}")
        response_data = {
            "type": "chat_message",
            "action": event["action"],
            "message": event["message"],
            "message_id": event["message_id"],
            "timestamp": event["timestamp"],
            "message_type": event["message_type"],
            "attachments": event.get("attachments", []),
            "chat_message_type": event.get("chat_message_type", "text"),
            "is_dummy": event.get("is_dummy", False),
        }

        # Add attachment_id if present
        if "attachment_id" in event:
            response_data["attachment_id"] = event["attachment_id"]

        if "human_message" in event:
            response_data["human_message"] = event["human_message"]
        if "human_message_timestamp" in event:
            response_data["human_message_timestamp"] = event["human_message_timestamp"]
        if "avatar_message_timestamp" in event:    
            response_data["avatar_message_timestamp"] = event["avatar_message_timestamp"]
        # Optional dynamic fields
        for field in ["status", "required_tokens", "current_tokens", "subscription_status"]:
            if field in event:
                response_data[field] = event[field]

        # ✅ Add the new status flags
        user_status = await self.get_user_chat_status()
        response_data.update(user_status)

        await self.send(text_data=json.dumps(response_data))

    async def chat_message_v2(self, event):
        """
        Enhanced WebSocket handler for new app clients.
        Includes user subscription and free-message flags.
        """
        activity_logger.info(f"[CHAT MESSAGE V2] Event: {event}")

        response_data = {
            "type": "chat_message_v2",
            "action": event.get("action"),
            "message": event.get("message"),
            "message_id": event.get("message_id"),
            "timestamp": event.get("timestamp"),
            "message_type": event.get("message_type"),
            "attachments": event.get("attachments", []),
            "chat_message_type": event.get("chat_message_type", "text"),
            "is_dummy": event.get("is_dummy", False),
        }
        # Add attachment_id if present
        if "attachment_id" in event:
            response_data["attachment_id"] = event["attachment_id"]
        if "human_message" in event:
            response_data["human_message"] = event["human_message"]
        if "human_message_timestamp" in event:
            response_data["human_message_timestamp"] = event["human_message_timestamp"] 
        if "avatar_message_timestamp" in event:    
            response_data["avatar_message_timestamp"] = event["avatar_message_timestamp"]   
        # Optional dynamic fields
        for field in ["status", "required_tokens", "current_tokens", "subscription_status", "is_subscription_active", "remaining_free_messages", "is_free_message_over"]:
            if field in event:
                response_data[field] = event[field]

        # ✅ Add the new status flags
        user_status = await self.get_user_chat_status()
        response_data.update(user_status)
        activity_logger.debug(f"[chat_message_v2] Sending response: {response_data}")
        await self.send(text_data=json.dumps(response_data))
    # ----------------------------
    # Webhook Response Helper Methods
    # ----------------------------

    async def get_country_from_ip(self, ip):
        try:
            async with httpx.AsyncClient(timeout=3) as client:
                resp = await client.get(f"https://ipinfo.io/{ip}/json")
            if resp.status_code == 200:
                data = resp.json()
                country_code = data.get("country")
                if country_code:
                    country = pycountry.countries.get(alpha_2=country_code)
                    return country.name if country else country_code
        except Exception as e:
            activity_logger.error(f"[GeoIP Error] {e}")
        return None

    @database_sync_to_async
    def update_chat_country(self, chat, country):
        chat.country = country
        chat.save(update_fields=["country"])

    @database_sync_to_async
    def get_active_themes(self):
        from chat.models import Theme
        return list(Theme.objects.filter(is_active=True).values_list("name", flat=True))

    @database_sync_to_async
    def create_avatar_only_message(self, avatar_text):
        chat = Chat.objects.get(chat_id=self.chat_id)
        msg = Message.objects.create(
            chat=chat,
            avatar_message=avatar_text,
        )
        chat.last_message = msg
        self.avatar_last_message = avatar_text
        
        chat.save()
        return {
            "id": msg.id,
            "instance": msg,
            "avatar_message": msg.avatar_message,
            "avatar_message_timestamp": msg.avatar_message_timestamp.isoformat(),
        }
    
    @database_sync_to_async
    def should_ai_start_conversation(self):
        chat = Chat.objects.get(chat_id=self.chat_id)
        if not chat.last_message:
            return True  # 🟢 First ever chat → AI starts
        time_since_last = timezone.now() - chat.last_message.created_at
        return time_since_last.total_seconds() > 1800
    
    @database_sync_to_async
    def store_pending_image_info(self, message_id, attachment_id, file_path):
        """Store information about pending image generation for webhook callback."""
        cache_key = f"pending_image_{self.chat_id}_{message_id}"
        activity_logger.info(f"Storing pending image info in cache with key {cache_key}")
        cache.set(cache_key, {
            "attachment_id": attachment_id,
            "file_path": file_path,
            "chat_id": self.chat_id,
            "user_id": self.user_id
        }, timeout=3600)  # 1 hour timeout
        
    @database_sync_to_async
    def get_pending_image_info(self, message_id):
        """Get stored information about pending image generation."""
        cache_key = f"pending_image_{self.chat_id}_{message_id}"
        activity_logger.info(f"Retrieving pending image info from cache with key {cache_key}")
        return cache.get(cache_key)
        
    @database_sync_to_async
    def cleanup_pending_image_info(self, message_id):
        """Clean up stored information after image generation is complete."""
        cache_key = f"pending_image_{self.chat_id}_{message_id}"
        cache.delete(cache_key)
        activity_logger.info(f"Deleted pending image info from cache with key {cache_key}")
        
    @database_sync_to_async
    def send_image_completion_notification(self, message_id):
        """Send push notification when image generation is complete and user is offline."""
        title = f"{self.avatar_name or 'Avatar'}"
        body = "📸 Your photo is ready!"
        if self.user_id:
            activity_logger.info(f"Sending image completion notification to user {self.user_id}")
            send_push_notification(
                user_id=self.user_id,
                title=title,
                body=body,
                data={
                    "chat_id": str(self.chat_id), 
                    "message_id": message_id,
                    "type": "image_complete",
                    "click_action": "NOTIFICATION_CLICK_ACTION"
                },
            )

    # ----------------------------
    # Internal helper methods
    # ----------------------------
    async def join_chat_groups(self):
        self.room_group_name = f"chat_{self.chat_id}"
        self.user_group_name = f"user_{self.user.id}"
        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.channel_layer.group_add(self.user_group_name, self.channel_name)
        

    async def get_token_from_query(self):
        parsed_qs = parse_qs(self.scope.get("query_string", b"").decode())
        token_list = parsed_qs.get("token")
        return token_list[0] if token_list else None

    async def get_avatar_id_from_request(self):
        parsed_qs = parse_qs(self.scope.get("query_string", b"").decode())
        avatar_list = parsed_qs.get("avatar")
        return int(avatar_list[0]) if avatar_list else None


    @database_sync_to_async
    def start_webhook_image_generation(self, *, avatar, prompt, target_path, user, mode, attachment=None):
        """
        Wrapper to call the webhook-based image generation service.
        Now includes attachment parameter to link with PendingImageJob.
        """
        return start_image_generation_with_webhook(
            avatar=avatar,
            prompt=prompt,
            target_path=target_path,
            user=user,
            mode=mode,
            attachment=attachment
        )
    @database_sync_to_async
    def update_attachment_status_to_failed(self, attachment):
        """
        Update attachment's related job status to failed.
        """
        try:
            if hasattr(attachment, 'image_job') and attachment.image_job:
                attachment.image_job.status = 'failed'
                attachment.image_job.save()
        except Exception as e:
            activity_logger.error(f"Failed to update attachment status: {e}")

    @database_sync_to_async
    def get_chat_by_id(self, chat_id):
        try:
            return Chat.objects.get(chat_id=chat_id)
        except Chat.DoesNotExist:
            return None

    @database_sync_to_async
    def get_user_from_token(self, token):
        try:
            access_token = AccessToken(token)
            user_id = access_token["user_id"]
            return User.objects.get(id=user_id)
        except Exception:
            return None

    @database_sync_to_async
    def get_or_create_chat(self, user_id, avatar_id, custom_chat_id):
        existing = Chat.objects.filter(user_id=user_id, avatar_id=avatar_id).first()
        if existing:
            return existing
        user = User.objects.get(id=user_id)
        avatar = Avatar.objects.get(id=avatar_id)
        return Chat.objects.create(chat_id=custom_chat_id, user=user, avatar=avatar)

    @database_sync_to_async
    def save_message(self, message_text, message_type):
        chat = Chat.objects.get(chat_id=self.chat_id)
        new_msg = Message.objects.create(
            chat=chat, human_message=message_text, message_type=message_type
        )
        chat.last_message = new_msg
        chat.save()
        activity_logger.info(f"Saved new message {new_msg.id} in chat {self.chat_id}")
        return {
            "id": new_msg.id,
            "instance": new_msg,
            "human_message": new_msg.human_message,
            "human_message_timestamp": new_msg.human_message_timestamp.isoformat(),
            "message_type": new_msg.message_type,
        }

    @database_sync_to_async
    def save_avatar_message(self, message_id, avatar_text):
        try:
            activity_logger.info(f"Saving avatar message for avatar_text {avatar_text}")
            msg = Message.objects.get(id=message_id)
            msg.avatar_message = avatar_text
            msg.save()
            self.avatar_last_message = avatar_text
            activity_logger.info(f"Saved avatar message for message {message_id}")
            return {
                "id": msg.id,
                "instance": msg,
                "avatar_message": msg.avatar_message,
                "avatar_message_timestamp": (
                    msg.avatar_message_timestamp.isoformat()
                    if msg.avatar_message_timestamp
                    else timezone.now().isoformat()
                ),
            }
        except Message.DoesNotExist:
            activity_logger.error(f"Message with ID {message_id} does not exist for avatar message update.")
            return {
                "id": message_id,
                "avatar_message": avatar_text,
                "avatar_message_timestamp": timezone.now().isoformat(),
            }
        
    @database_sync_to_async
    def save_attachment_file(self, file_path, attachment):
        try:
            activity_logger.info(f"Saving avatar attachment for attachment_id {attachment.id}")
            attachment_obj = Attachment.objects.get(id=attachment.id)

            # Correct way to set file path
            attachment_obj.file.name = file_path
            attachment_obj.save(update_fields=["file"])

            activity_logger.info(f"Saved file path for attachment {attachment_obj.id}: {file_path}")

            return {
                "id": attachment_obj.id,
                "instance": attachment_obj,
                "file": attachment_obj.file.url if attachment_obj.file else None
            }
        except Attachment.DoesNotExist:
            activity_logger.error(f"Attachment with ID {attachment.id} does not exist.")
            return {"id": attachment.id, "file": None}

    @database_sync_to_async
    def get_last_avatar_message(self, chat):
        if chat and chat.last_message and chat.last_message.avatar_message:
            return chat.last_message.avatar_message
        return None


    @database_sync_to_async
    def update_attachment_job_status(self, attachment_id, status):
        """
        Update the status of an attachment's related PendingImageJob.
        """
        try:
            activity_logger.info(f"Updating attachment {attachment_id} job status to {status}")
            from chat.models import Attachment
            attachment = Attachment.objects.get(id=attachment_id)
            if hasattr(attachment, 'image_job') and attachment.image_job:
                attachment.image_job.status = status
                attachment.image_job.save()
        except Exception as e:
            activity_logger.error(f"Failed to update attachment job status: {e}")
            
    @database_sync_to_async
    def update_message(self, message_id, new_text, message_type):
        try:
            msg = Message.objects.get(id=message_id, chat__chat_id=self.chat_id)
            msg.human_message = new_text
            msg.message_type = message_type
            if not msg.human_message_timestamp:
                msg.human_message_timestamp = timezone.now()
            msg.save()

            msg.chat.last_message = msg
            msg.chat.save()
            
            activity_logger.info(f"Updated message {message_id} in chat {self.chat_id}")
            return {
                "id": msg.id,
                "instance": msg,
                "human_message": msg.human_message,
                "human_message_timestamp": msg.human_message_timestamp.isoformat(),
                "message_type": msg.message_type,
            }
        except Message.DoesNotExist:
            activity_logger.error(f"Message with ID {message_id} does not exist for update.")
            return self.save_message(new_text, message_type)

    @database_sync_to_async
    def save_system_message_for_image_request(self, system_text):
        try:
            chat = Chat.objects.get(chat_id=self.chat_id)
            new_msg = Message.objects.create(
                chat=chat,
                human_message="",
                avatar_message=system_text,
                message_type="avatar_message",
            )
            chat.last_message = new_msg
            chat.save()
            activity_logger.info(f"Saved system message for image request: {system_text}")
            return {
                "id": new_msg.id,
                "instance": new_msg,
                "avatar_message": new_msg.avatar_message,
                "avatar_message_timestamp": (
                    new_msg.avatar_message_timestamp.isoformat()
                    if new_msg.avatar_message_timestamp
                    else timezone.now().isoformat()
                ),
            }
        except Exception as e:
            activity_logger.error(f"Failed to save system message: {e}")
            return {
                "id": None,
                "avatar_message": system_text,
                "avatar_message_timestamp": timezone.now().isoformat(),
            }

    @database_sync_to_async
    def get_recent_chat_history(self, limit=10):
        messages = (
            Message.objects.filter(chat__chat_id=self.chat_id)
            .order_by("-human_message_timestamp")[:limit]
            .values("human_message", "avatar_message", "human_message_timestamp")
        )
        history = []
        last_role = None
        last_assistant_content = None  # track last assistant reply to deduplicate loops

        for msg in reversed(messages):
            human_msg = msg["human_message"] or ""
            avatar_msg = msg["avatar_message"] or ""

            # 🧩 USER messages
            if human_msg:
                history.append({"role": "user", "content": human_msg})
                last_role = "user"

            # 🧩 AVATAR (AI) messages
            if avatar_msg:
                # ⚠️ Skip system warning / subscription-related / error messages
                lower_msg = avatar_msg.lower()
                if lower_msg in self.system_warning_phrases or any(phrase.lower() in lower_msg for phrase in self.system_warning_phrases):
                    continue

                if last_role == "assistant":
                    continue

                # 🧹 Sanitize tool_call / function-call artefacts stored in DB
                #    so they never confuse the LLM in subsequent turns.
                _tool_call_kws = ["<tool_call>", "<function=generate_image", "[generate_image]"]
                if any(kw in lower_msg for kw in _tool_call_kws):
                    # Replace with a neutral emoji so the turn-structure stays valid
                    avatar_msg = "😊"

                # 🔁 Deduplicate: skip if this assistant reply is identical to the last one
                #    (prevents repetition loops building up from stuck responses in the DB)
                if avatar_msg == last_assistant_content:
                    continue

                history.append({"role": "assistant", "content": avatar_msg})
                last_role = "assistant"
                last_assistant_content = avatar_msg

        # ✅ Ensure last entry is always user before sending to AI
        if history and history[-1]["role"] == "assistant":
            history = history[:-1]

        return history

    @database_sync_to_async
    def get_avatar_prompt(self, saved_message):
        avatar = self.chat.avatar
        self.avatar_name = avatar.name or "Avatar"
        data = AvatarChatPromptSerializer(avatar).data
        today = datetime.today().strftime("%B %d, %Y")
        persona_type = data.get("persona_type", {}).get("label", "")
        categories = {
            category["label"]: [
                option["label"] for option in category.get("options", [])
            ]
            for category in data.get("categories", [])
        }

        exclude_keys = {"Attitude"}

        formatted_traits = ", ".join(
            f"{key}: {', '.join(values)}"
            for key, values in categories.items()
            if key not in exclude_keys and any(values)  # skip excluded + empty
        )
        
        # Simple gender detection: Girlfriend = female, Boyfriend = male
        from personas.utils import get_gender_from_persona_type
        is_female, _ = get_gender_from_persona_type(persona_type)
        avatar_gender = "female" if is_female else "male"
        
        chat_prompt = CHAT_PROMPT.format(
            avatar_name=self.avatar_name,
            user_name=self.user.full_name or "User",
            user_interest_gender=self.user.is_interested,
            avatar_gender=avatar_gender,
            persona_type=persona_type,
            traits=formatted_traits,
            today=today,
        )

        activity_logger.info(f"Avatar base prompt before context: {chat_prompt}")
        if saved_message:
            _last_msg = self.avatar_last_message or ""
            # 🧹 Don't leak tool_call artefacts into the system prompt
            _tool_call_kws = ["<tool_call>", "<function=generate_image", "[generate_image]"]
            if any(kw in _last_msg.lower() for kw in _tool_call_kws):
                _last_msg = "[sent a photo]"

            if not _last_msg in self.system_warning_phrases and not any(phrase.lower() in _last_msg.lower() for phrase in self.system_warning_phrases):
                chat_prompt += (
                    f'\n\nREFERENCE CONTEXT: The last thing you (the avatar) said was: '
                    f'"{_last_msg}". '
                    f'If the user’s current message refers to it, continue naturally.'
                )
            chat_prompt += (
                f'\n\nCURRENT MESSAGE LANGUAGE: The user just wrote: '
                f'"{saved_message["human_message"]}". '
                f'Respond in THIS SAME language only.'
            )


        self.avatar_persona_type = persona_type
        self.avatar_categories = categories
        self.avatar_formatted_traits = formatted_traits
        activity_logger.info(f"Generated avatar prompt for {self.avatar_name}: {chat_prompt}")
        return chat_prompt

    async def generate_theme_based_starter(self, avatar_name, persona_type, traits, themes):
        """
        Generate AI starter based on avatar persona, traits, history, and random active theme.
        """
        # Pick a theme
        chosen_theme = random.choice(themes) if themes else "Casual Chat"

        # Fetch history
        history = await self.get_recent_chat_history(limit=10)

        # System instructions
        system_prompt = (
            f"You are {avatar_name}, a {persona_type} with traits: {traits}. "
            f"You’re chatting in a dating app, and your job is to text first like someone’s crush, girlfriend, or boyfriend — "
            f"not like a stranger or a formal person. "
            f"Use the theme '{chosen_theme}' for light inspiration, but blend it into your vibe so it feels effortless. "
            f"Keep it super short (1–2 sentences), lighthearted, and human — "
            f"like texting someone you already have a spark with. "
            f"You can use emojis, slang, or quirky phrasing if it matches your personality. "
            f"Do not introduce yourself or mention AI. "
            f"Goal: feel spontaneous, personal, and make the other person instantly want to reply."
        )

        # Build conversation
        messages = [{"role": "system", "content": system_prompt}]

        # Only include history if it exists
        if history:
            messages.extend(history)

        # Ask GPT with fallback
        try:
            response = await asyncio.to_thread(
                client.chat.completions.create,
                model=get_chat_model(),
                messages=messages,
                temperature=0.9,
            )
            return response.choices[0].message.content.strip()
        except Exception as e:
            activity_logger.error(f"Error generating theme starter from OpenAI: {e}")
            return f"Hey! How has your day been treating you?"


    async def generate_ai_prompt(self, full_prompt_text):
        try:
            activity_logger.info(f"Generating AI prompt for text: {full_prompt_text}")
            system_prompt = (
                "You are an expert AI image prompt engineer for photorealistic human generation. "
                "Your goal is to produce one concise, polished prompt under 60 words describing a realistic, fully clothed person. "
                "Explicitly specify gender as 'male' or 'female' only — never use words like man, woman, boy, or girl. "
                "Infer gender from the persona type (e.g., 'Girlfriend' → female, 'Boyfriend' → male, 'King' → male, 'Queen' → female). "
                "If the user specifies a gender, that overrides any implied gender. "
                "Always use pronouns consistent with gender ('he/him' for male, 'she/her' for female). "
                "Include detailed attributes such as age, ethnicity, face shape, hairstyle, tattoos, clothing, accessories, mood, pose, and environment. "
                "Prioritize user-provided attributes over defaults. "
                "When unspecified, infer natural, context-appropriate traits for the persona. "
                "Ensure all descriptions are photorealistic, emotionally engaging, modest, and natural — never sexual or explicit."
            )

            response = await asyncio.to_thread(
                client.chat.completions.create,
                model=get_chat_model(),
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": full_prompt_text},
                ],
                temperature=0.7,
            )
            usage = getattr(response, "usage", None)
            prompt_tokens = getattr(usage, "prompt_tokens", 0) if usage else 0
            completion_tokens = getattr(usage, "completion_tokens", 0) if usage else 0
            total_tokens = getattr(usage, "total_tokens", 0) if usage else 0
            input_price = 0.15 / 1_000_000
            output_price = 0.60 / 1_000_000
            input_cost = prompt_tokens * input_price
            output_cost = completion_tokens * output_price
            total_cost = input_cost + output_cost

            await self.update_message_cost_total_conversion_cost(
                total_tokens,
                input_cost,
                output_cost,
                total_cost,
                prompt_tokens,
                completion_tokens,
            )
            activity_logger.info(f"AI prompt generated with {total_tokens} tokens (Input: {prompt_tokens}, Output: {completion_tokens}) costing ${total_cost:.6f}")
            return response.choices[0].message.content.strip()
        except Exception:
            activity_logger.error("Error generating AI prompt", exc_info=True)
            return "I'm sorry, something went wrong while generating the image prompt."

    # Patterns that various LLMs use instead of the plain __GENERATE_IMAGE__ token
    _IMAGE_TRIGGER_PATTERNS = [
        "__GENERATE_IMAGE__",
        "<tool_call>",
        "<function=generate_image",
        "generate_image",
        "[generate_image]",
        "```generate_image",
    ]

    @staticmethod
    def _normalize_ai_reply(raw: str) -> str:
        """
        Normalize model output so that any variant of an image-generation
        signal (tool-call XML, markdown fences, etc.) is collapsed to the
        single canonical token ``__GENERATE_IMAGE__`` that the rest of the
        pipeline expects.
        """
        stripped = raw.strip()
        lower = stripped.lower()
        # Exact match first
        if stripped == "__GENERATE_IMAGE__":
            return "__GENERATE_IMAGE__"
        # Any output that contains a tool-call / function-call reference
        image_keywords = [
            "<tool_call>", "<function=generate_image", "generate_image",
            "[generate_image]", "```generate_image",
        ]
        if any(kw in lower for kw in image_keywords):
            activity_logger.info(
                "Model returned a tool-call variant for image generation; "
                f"normalising to __GENERATE_IMAGE__. Raw output: {stripped!r}"
            )
            return "__GENERATE_IMAGE__"
        return stripped

    @staticmethod
    def _sanitize_history(history: list) -> list:
        """
        Scrub any previously-stored tool_call / poisoned / error assistant messages
        from the conversation history before sending to the LLM.
        Also deduplicates consecutive identical assistant replies to prevent loops.
        """
        # Phrases that should never appear in the context window as assistant turns
        _bad_phrases = [
            "<tool_call>", "<function=generate_image", "[generate_image]",
            "something went wrong",
            "i'm sorry, something went wrong",
        ]
        sanitized = []
        last_assistant_content = None
        for msg in history:
            if msg.get("role") == "assistant":
                content = msg.get("content") or ""
                lower = content.lower()

                # Drop tool-call artefacts
                if any(kw in lower for kw in _bad_phrases):
                    # Keep turn-structure intact with a neutral placeholder
                    sanitized.append({"role": "assistant", "content": "😊"})
                    last_assistant_content = "😊"
                    continue

                # Deduplicate consecutive identical assistant replies (stuck-loop guard)
                if content == last_assistant_content:
                    continue

                last_assistant_content = content
            sanitized.append(msg)
        return sanitized

    async def generate_ai_response(self, history):
        history = self._sanitize_history(history)
        activity_logger.info(f"History for the avatar till now is: {history}")
        try:
            response = await asyncio.to_thread(
                client.chat.completions.create,
                model=get_chat_model(),
                messages=history,
                temperature=0.7,
            )
            usage = getattr(response, "usage", None)
            prompt_tokens = getattr(usage, "prompt_tokens", 0) if usage else 0
            completion_tokens = getattr(usage, "completion_tokens", 0) if usage else 0
            total_tokens = getattr(usage, "total_tokens", 0) if usage else 0
            input_price = 0.15 / 1_000_000
            output_price = 0.60 / 1_000_000
            input_cost = prompt_tokens * input_price
            output_cost = completion_tokens * output_price
            total_cost = input_cost + output_cost

            await self.update_message_cost_total_conversion_cost(
                total_tokens,
                input_cost,
                output_cost,
                total_cost,
                prompt_tokens,
                completion_tokens,
            )
            activity_logger.info(f"AI response generated with {total_tokens} tokens (Input: {prompt_tokens}, Output: {completion_tokens}) costing ${total_cost:.6f}")
            raw_reply = response.choices[0].message.content.strip()
            return self._normalize_ai_reply(raw_reply)
        except Exception:
            activity_logger.error("Error generating AI response", exc_info=True)
            return "I'm sorry, something went wrong while processing your message."

    @database_sync_to_async
    def update_message_cost_total_conversion_cost(
        self,
        total_tokens,
        input_cost,
        output_cost,
        total_cost,
        input_tokens,
        output_tokens,
    ):
        try:
            chat = Chat.objects.get(chat_id=self.chat_id)
            last_message = chat.last_message
            if last_message:
                last_message.message_cost = {
                    "input_cost": input_cost,
                    "output_cost": output_cost,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": total_tokens,
                }
                last_message.save()
            if chat.total_conversation_cost is None:
                chat.total_conversation_cost = 0.00
            from decimal import Decimal
            chat.total_conversation_cost += Decimal(str(total_cost))
            activity_logger.debug(f"Total conversation cost updated: {chat.total_conversation_cost}")
            chat.save()

        except Exception as e:
            activity_logger.error(f"Failed to update message cost: {e}")

    @database_sync_to_async
    def mark_user_online(self):
        cache.set(f"chat_{self.chat_id}_user_{self.user_id}_online", True, timeout=3600)

    @database_sync_to_async
    def mark_user_offline(self):
        if not hasattr(self, "user_id") or not hasattr(self, "chat_id"):
            return
        cache.set(f"chat_{self.chat_id}_user_{self.user_id}_online", False, timeout=3600)
        activity_logger.info(f"[OFFLINE] User {self.user_id} set offline in chat {self.chat_id}")

    @database_sync_to_async
    def is_user_online(self):
        return cache.get(f"chat_{self.chat_id}_user_{self.user_id}_online", False)

    @database_sync_to_async
    def send_push_notification_to_user(self, avatar_message):
        """
        Send push notification when an AI-generated text or image trigger occurs.
        (This is used for the initial avatar message creation case.)
        """
        user_id = self.user_id
        chat_id = self.chat_id
        message = avatar_message.get("avatar_message")
        is_image_message = message == "__GENERATE_IMAGE__"
        title = f"{self.avatar_name or 'Avatar'}"
        body = "📸 Photo" if is_image_message else message
        if user_id:
            send_push_notification(
                user_id=user_id,
                title=title,
                body=body,
                data={"chat_id": str(chat_id), "type": "avatar_message","click_action": "NOTIFICATION_CLICK_ACTION"},
            )
            
    @database_sync_to_async
    def _deduct_user_tokens(self, tokens_to_deduct):
        user = User.objects.filter(id=self.user.id).first()
        if user:
            user.update_used_tokens(tokens_to_deduct)
            activity_logger.info(
                f"Deducted {tokens_to_deduct} tokens from user {user.id}. Remaining: {user.remaining_tokens}"
            )

    @database_sync_to_async
    def _refund_user_tokens(self, tokens_to_refund):
        user = User.objects.filter(id=self.user.id).first()
        if user:
            user.update_used_tokens(-tokens_to_refund)
            activity_logger.info(
                f"Refunded {tokens_to_refund} tokens from user {user.id}. Remaining: {user.remaining_tokens}"
            )


def generate_reengagement_message(avatar, chat):
    """
    Generate a short, engaging AI message to re-engage inactive users.
    """

    # Fetch last 10 AI messages for context
    messages = (
        Message.objects.filter(chat=chat, avatar_message__isnull=False)
        .order_by("-avatar_message_timestamp")[:10]
    )
    
    # Filter out system messages including __GENERATE_IMAGE__
    SYSTEM_WARNING_PHRASES = [
        "You do not have an active subscription. Please subscribe to continue generating images! 📸",
        "I'd love to create an image for you, but you need at least 2 tokens.",
        "You do not have an active subscription. Please subscribe to continue chatting with me! 😊",
        "__GENERATE_IMAGE__",  # Filter out image generation triggers from chat history
    ]
    
    history = [
        {"role": "assistant", "content": msg.avatar_message}
        for msg in reversed(messages) 
        if msg.avatar_message and msg.avatar_message not in SYSTEM_WARNING_PHRASES
    ]

    # Fetch last human message
    last_user_msg = Message.objects.filter(
        chat=chat, human_message__isnull=False
    ).order_by("-human_message_timestamp").first()

    # Determine inactivity days
    if last_user_msg:
        inactivity_days = (timezone.now() - last_user_msg.human_message_timestamp).days
    else:
        inactivity_days = 1

    # Greeting based on current hour (user local time can be passed later)
    local_hour = timezone.now().hour
    if 5 <= local_hour < 12:
        greeting = "Good morning"
    elif 12 <= local_hour < 17:
        greeting = "Good afternoon"
    elif 17 <= local_hour < 21:
        greeting = "Good evening"
    else:
        greeting = "Hello"

    # Determine urgency / tone
    if inactivity_days >= 7:
        urgency_tone = "long time no chat! Be extra warm and enticing."
    elif inactivity_days >= 3:
        urgency_tone = "been a few days. Gently nudge them to reply."
    else:
        urgency_tone = "quick friendly check-in."

    # Serialize avatar info
    data = AvatarChatPromptSerializer(avatar).data
    avatar_name = avatar.name or "Avatar"
    persona_type = data.get("persona_type", {}).get("label", "")
    
    categories = {
        category["label"]: [
            option["label"] for option in category.get("options", [])
        ]
        for category in data.get("categories", [])
    }
    
    formatted_traits = ", ".join(
        f"{key}: {', '.join(values)}"
        for key, values in categories.items()
        if key not in {"Attitude"} and any(values)
    )

    today = timezone.localtime().strftime("%B %d, %Y")

    # Build dynamic system prompt
    system_prompt = (
        f"{greeting}! You are {avatar_name}, a {persona_type} with traits: {formatted_traits}. "
        f"Today is {today}. The user has not messaged you for {inactivity_days} day(s). "
        f"Your goal: send a {urgency_tone} "
        f"The user hasn't messaged you in over 24 hours. "
        f"Keep it short (1-2 sentences), playful, engaging, and context-aware. "
        f"Reference previous interactions subtly if possible. "
        f"Examples: 'Hey stranger 😏 miss me?', 'Where'd you go? I was just thinking about you...', "
        f"'You've been quiet... everything okay? 💭'"
        f"Use different wording, tone, and emojis each time."
    )

    # Build conversation for AI
    api_messages = [{"role": "system", "content": system_prompt}]
    if history:
        print("--- Stored AI Chat History for Re-engagement ---")
        for message in history:
            print(f"- {message['content']}")
        print("--------------------------------------------------")
        api_messages.extend(history)


    try:
        response = client.chat.completions.create(
            model=get_chat_model(),
            messages=api_messages,
            temperature=0.7,
            max_tokens=50
        )
        return response.choices[0].message.content.strip()
    except Exception as e:
        activity_logger.error(f"Failed to generate reengagement message for chat {chat.chat_id}: {e}", exc_info=True)
        return "Hey! Haven't heard from you in a while... miss chatting with you 💭"