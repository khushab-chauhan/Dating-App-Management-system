import json
import logging
import os
import random
from functools import wraps

import pycountry
import requests
from channels.db import database_sync_to_async
from django.conf import settings
from rest_framework import status
from rest_framework.response import Response

from account.models import GuestUser
from account.models import User
from backend import messages
from personas.models import Avatar
from personas.models import GuestAvatarMapping

logger = logging.getLogger(__name__)

def has_active_subscription(func):
    """
    Decorator to check if the user has an active subscription.
    Works with both function-based views and APIView methods.
    """
    @wraps(func)
    def wrapper(*args, **kwargs):
        # Handle both CBV (self, request, ...) and FBV (request, ...)
        request = args[1] if len(args) >= 2 else args[0]

        if not hasattr(request, "user") or not request.user.is_authenticated:
            return Response(
                {"message": messages.AUTHENTICATION_REQUIRED},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        user = request.user
        if not getattr(user, "isCurrentlyEnabledSubscription", False):
            return Response(
                {"message": messages.NO_ACTIVE_SUBSCRIPTION},
                status=status.HTTP_402_PAYMENT_REQUIRED,
            )

        return func(*args, **kwargs)

    return wrapper


def has_active_subscription_and_tokens_for_avatar(min_tokens=5):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(self, request, *args, **kwargs):

            user = getattr(request, "user", None)
            # 1. Handle Guest user
            if isinstance(user, GuestUser):
                # Check how many avatars this guest has already created
                avatar_count = GuestAvatarMapping.objects.filter(user_id=user).count()
                if avatar_count >= 1:
                    return Response(
                        {"message": messages.GUEST_USER_AVATAR_LIMIT_REACHED},
                        status=status.HTTP_403_FORBIDDEN
                    )
                return view_func(self, request, *args, **kwargs)

            # 2. Handle normal authenticated user
            if not user or not user.is_authenticated:
                return Response(
                    {"message": messages.AUTHENTICATION_REQUIRED},
                    status=status.HTTP_401_UNAUTHORIZED
                )

            # ✅ Always give 1 free avatar (subscribed or not)
            avatar_count = Avatar.objects.filter(user=user).count()
            if avatar_count == 0:
                return view_func(self, request, *args, **kwargs)

            # After first avatar -> check subscription
            if not getattr(user, "isCurrentlyEnabledSubscription", False):
                return Response(
                    {"message":messages.FREE_AVATAR_LIMIT_REACHED}, 
                    status=status.HTTP_403_FORBIDDEN
                )

            # Token check
            if user.remaining_tokens < min_tokens:
                return Response(
                    {"message": f"Not enough tokens. Minimum {min_tokens} required."},
                    status=status.HTTP_403_FORBIDDEN
                )

            # ✅ Deduct tokens here
            user.update_used_tokens(min_tokens)

            return view_func(self, request, *args, **kwargs)

        return wrapper
    return decorator



def has_active_subscription_and_tokens(min_tokens=2):
    """
    Decorator to check if the user has an active subscription AND sufficient tokens.
    Also deducts one token from the user after successful validation.
    """
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            # Handle both CBV (self, request, ...) and FBV (request, ...)
            request = args[1] if len(args) >= 2 else args[0]

            if not hasattr(request, "user") or not request.user.is_authenticated:
                return Response(
                    {"message": messages.AUTHENTICATION_REQUIRED},
                    status=status.HTTP_401_UNAUTHORIZED,
                )

            user = request.user
            # Reuse subscription check
            if not getattr(user, "isCurrentlyEnabledSubscription", False):
                return Response(
                    {"message":messages.NO_ACTIVE_SUBSCRIPTION},
                    status=status.HTTP_402_PAYMENT_REQUIRED,
                )

            # Token check
            if not hasattr(user, "remaining_tokens") or user.remaining_tokens < min_tokens:
                return Response(
                    {"message": f"At least {min_tokens} tokens are required."},
                    status=status.HTTP_402_PAYMENT_REQUIRED,
                )

            user.update_used_tokens(min_tokens)

            return func(*args, **kwargs)

        return wrapper
    return decorator


def has_active_subscription_chat(func):
    """
    Decorator to check if the WebSocket user has an active subscription.
    If no subscription, saves a system message and sends subscription expired response.
    """
    @wraps(func)
    async def wrapper(self, *args, **kwargs):
        # Check if user exists and is authenticated
        if not hasattr(self, 'user') or not self.user:
            await self.send(text_data=json.dumps({
                "error": "Authentication required.",
                "action": "error"
            }))
            return

        user = await database_sync_to_async(lambda: User.objects.filter(id=self.user.id).first())()

        # Check subscription status
        user_has_subscription = await database_sync_to_async(
            lambda: getattr(user, "isCurrentlyEnabledSubscription", False)
        )()
        
        if not user_has_subscription:
            free_count = await database_sync_to_async(
                lambda: getattr(getattr(user, "setting", None), "free_message_count", 0)
            )()
            if free_count > 0:
                # Allow free message and decrement count
                def decrement_free_count():
                    if hasattr(user, "setting") and user.setting:
                        user.setting.free_message_count -= 1
                        user.setting.save(update_fields=["free_message_count"])
                        return user.setting.free_message_count
                    return 0

                remaining = await database_sync_to_async(decrement_free_count)()
                logger.info(f"User {user.id} used a free message. Remaining: {remaining}")
                return await func(self, *args, **kwargs)
            
            # Save system message about subscription expiry
            saved_message = args[0] if args else None  # This should be the saved_message from handle_avatar_reply
            
            if saved_message and saved_message.get("id"):
                subscription_message = "You do not have an active subscription. Please subscribe to continue chatting with me! 😊"
                avatar_message = await self.save_avatar_message(
                    saved_message["id"],
                    subscription_message
                )
                logger.info(f"Saved subscription expired message for user {user.id}")
                # Get user's current token count
                user_tokens = await database_sync_to_async(lambda: getattr(user, "remaining_tokens", 0))()
                
                # Send subscription expired message to WebSocket with full structure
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
                        "status": "subscribe_now",
                        "current_tokens": user_tokens,
                        "subscription_status": False,
                    }
                )

                logger.info(f"User {user.id} attempted to use chat without active subscription")
                return

        # If subscription is active, proceed with the original function
        return await func(self, *args, **kwargs)
    
    return wrapper


def has_sufficient_tokens_image_generation(min_tokens=2):  # Changed default to 2
    """
    Decorator to check if the WebSocket user has sufficient tokens for image generation.
    If insufficient tokens, saves a system message and sends an error response.
    Also deducts tokens after successful validation.
    """
    def decorator(func):
        @wraps(func)
        async def wrapper(self, *args, **kwargs):
            # Check if user exists and is authenticated
            if not hasattr(self, 'user') or not self.user:
                await self.send(text_data=json.dumps({
                    "error": "Authentication required.",
                    "action": "error"
                }))
                return
            
            # Get the attachment and path from the arguments (from start_image_generation)
            attachment = args[0] if args else None
            path = args[1] if len(args) > 1 else None
            
            # Fetch user from DB
            user = await database_sync_to_async(lambda: User.objects.filter(id=self.user.id).first())()

            # Get user's current token count
            user_tokens = await database_sync_to_async(lambda: getattr(user, "remaining_tokens", 0))()

            # Check subscription status
            user_has_subscription = await database_sync_to_async(lambda: getattr(user, "isCurrentlyEnabledSubscription", False))()
            
            if not user_has_subscription:
                # Get the original human message to link the system response
                if attachment and hasattr(attachment, 'message'):
                    # Use save_avatar_message to link to the original human message
                    insufficient_message = await self.save_avatar_message(
                        attachment.message.id,
                        "You do not have an active subscription. Please subscribe to continue generating images! 📸"
                    )
                    
                    
                    static_avatars_path = "static/avatars/dummy/boyfriend-images/02_A_young_man_with_light_body_hair_subtle_and_natu.jpeg"
                    dummy_image_url = f"{settings.BE_DOMAIN}/{static_avatars_path}"
                    attachments = {
                        "file": dummy_image_url,
                        "is_dummy": True
                    }

                    await self.save_attachment_file(static_avatars_path, attachment)
                    await self.channel_layer.group_send(
                        self.room_group_name,
                        {
                        "type": "chat_message_v2",
                        "action": "update",
                        "message": "__GENERATE_IMAGE__",
                        "message_id": str(insufficient_message["id"]),
                        "timestamp": insufficient_message["avatar_message_timestamp"],
                        "message_type": "avatar_message",
                        "attachments": dummy_image_url,
                        "is_dummy": True,
                        "user_subscription_status": "subscription_expired",
                        "required_tokens": min_tokens,
                        "current_tokens": user_tokens,
                        "subscription_status": False,
                        "chat_message_type": "image",
                    })
                    await self.channel_layer.group_send(
                        self.room_group_name,
                        {
                            "type": "chat_message",
                            "action": "update",
                            "message": insufficient_message["avatar_message"],
                            "message_id": str(insufficient_message["id"]),
                            "timestamp": insufficient_message["avatar_message_timestamp"],
                            "message_type": "avatar_message",
                            "attachments": [],
                            "status": "subscription_expired",
                            "user_subscription_status": "subscription_expired",
                            "required_tokens": min_tokens,  # Added missing field
                            "current_tokens": user_tokens,  # Added missing field
                            "subscription_status": False,
                            "chat_message_type": "text",
                        },
                    )
                return
            
            # Check token count
            if user_tokens < min_tokens:
                # Get the original human message to link the system response
                if attachment and hasattr(attachment, 'message'):
                    # Use save_avatar_message to link to the original human message
                    insufficient_message = await self.save_avatar_message(
                        attachment.message.id,
                        f"I'd love to create an image for you, but you need at least {min_tokens} tokens. You currently have {user_tokens} tokens. Please purchase more to continue! 💫"
                    )
                    
                    
                    static_avatars_path = "static/avatars/dummy/boyfriend-images/02_A_young_man_with_light_body_hair_subtle_and_natu.jpeg"
                    dummy_image_url = f"{settings.BE_DOMAIN}/{static_avatars_path}"
                    attachments = {
                        "file": dummy_image_url,
                        "is_dummy": True
                    }

                    await self.save_attachment_file(static_avatars_path, attachment)
                    await self.channel_layer.group_send(
                        self.room_group_name,
                        {
                        "type": "chat_message_v2",
                        "action": "update",
                        "message": "__GENERATE_IMAGE__",
                        "message_id": str(insufficient_message["id"]),
                        "timestamp": insufficient_message["avatar_message_timestamp"],
                        "message_type": "avatar_message",
                        "attachments": dummy_image_url,
                        "is_dummy": True,
                        "user_subscription_status": "insufficient_tokens",
                        "required_tokens": min_tokens,
                        "current_tokens": user_tokens,
                        "subscription_status": False,
                        "chat_message_type": "image",
                    })
                    await self.channel_layer.group_send(
                        self.room_group_name,
                        {
                            "type": "chat_message",
                            "action": "update",
                            "message": insufficient_message["avatar_message"],
                            "message_id": str(insufficient_message["id"]),
                            "timestamp": insufficient_message["avatar_message_timestamp"],
                            "message_type": "avatar_message",
                            "attachments": [],
                            "status": "insufficient_tokens",
                            "required_tokens": min_tokens,
                            "current_tokens": user_tokens,
                            "subscription_status": True,
                            "show_subscription_popup": False,
                            "user_subscription_status": "insufficient_tokens",
                            "chat_message_type": "text"
                        },
                    )
                    if insufficient_message["avatar_message"] == "I'd love to create an image for you, but you need at least 2 tokens. You currently have 1 tokens. Please purchase more to continue! 💫":
                        logger.info(f"User {user.id} has exactly 1 token left, sending special message.")
                        await self.channel_layer.group_send(
                            self.room_group_name,
                            {
                                "type": "chat_message",
                                "action": "update",
                                "message": "__GENERATE_IMAGE__",
                                "message_id": str(insufficient_message["id"]),
                                "timestamp": insufficient_message["avatar_message_timestamp"],
                                "message_type": "avatar_message",
                                "attachments": dummy_image_url,
                                "is_dummy": True,
                                "status": "insufficient_tokens",
                                "required_tokens": min_tokens,
                                "current_tokens": user_tokens,
                                "subscription_status": False,
                                "show_subscription_popup": False,
                                "user_subscription_status": "insufficient_tokens",
                                "chat_message_type": "image"
                            },
                        )

                logger.info(f"User {user.id} attempted image generation with insufficient tokens: {user_tokens}/{min_tokens}")
                return
            
            # Deduct tokens before proceeding
            await self._deduct_user_tokens(min_tokens)
            
            # If tokens are sufficient, proceed with the original function
            return await func(self, *args, **kwargs)
        
        return wrapper
    return decorator


def with_geoip(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        ip = request.META.get("HTTP_X_FORWARDED_FOR", request.META.get("REMOTE_ADDR"))
        try:
            resp = requests.get(f"https://ipinfo.io/{ip}/json", timeout=3)
            logger.info(f"GeoIP response: {resp.json()}")

            if resp.status_code == 200:
                data = resp.json()
                country_code = data.get("country")
                if country_code:
                    country = pycountry.countries.get(alpha_2=country_code)
                    request.user_country = country.name if country else country_code
        except Exception as e:
            logger.error(f"[GeoIP Error] {e}")
        return view_func(request, *args, **kwargs)
    return wrapper