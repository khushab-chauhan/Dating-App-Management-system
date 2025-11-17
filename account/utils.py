import json
import os

import requests
from admin_searchable_dropdown.filters import AutocompleteFilter
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.core.mail import get_connection
from django.template.loader import render_to_string
from dotenv import load_dotenv

from account.models import CustomFCMDevice
from account.models import GuestUser
from backend.firebase_service import init_firebase
from personas.models import Avatar

load_dotenv()
import logging

logger = logging.getLogger(__name__)


# Try importing Firebase Admin SDK
try:
    import firebase_admin
    from firebase_admin import credentials
    from firebase_admin import messaging
    FIREBASE_ADMIN_AVAILABLE = True
except ImportError:
    FIREBASE_ADMIN_AVAILABLE = False


def send_password_reset_email(user, password):
    """
    Sends a password reset email to a given user.

    Args:
        user (User): Django user instance.
        password (str): New password to send in the email.

    Returns:
        None
    """
    context = {
        "name": user.full_name,
        "new_password": password,
        "domain": settings.BE_DOMAIN.rstrip("/"),
    }

    subject = "Reset Your Password"
    from_addr = settings.DEFAULT_FROM_EMAIL
    to_email = [user.email]

    # Render the HTML email content
    html_content = render_to_string("email_templates/reset-password.html", context)

    try:
        connection = get_connection()  # Default EMAIL_BACKEND
        email = EmailMultiAlternatives(
            subject=subject,
            from_email=from_addr,
            to=to_email,
            connection=connection,
        )
        email.attach_alternative(html_content, "text/html")
        email.send()
    except Exception as exc:
        # Log error instead of printing (use Django logging in production)
        pass


def send_firebase_notification_http(registration_ids, title, body, data=None, image=None):
    firebase_server_key = settings.FCM_DJANGO_SETTINGS.get('FCM_SERVER_KEY')
    if not firebase_server_key:
        return None

    url = "https://fcm.googleapis.com/fcm/send"
    headers = {
        'Authorization': f'key={firebase_server_key}',
        'Content-Type': 'application/json'
    }
    notification_payload = {
        'title': title,
        'body': body,
        'sound': 'default',
        'badge': '1'
    }
    if image:
        notification_payload['image'] = image   # 👈 attach avatar/app logo

    payload = {
        'registration_ids': registration_ids,
        'notification': notification_payload,
        'data': data or {},
        'priority': 'high'
    }

    try:
        response = requests.post(url, headers=headers, data=json.dumps(payload))
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException:
        return None



def send_firebase_notification_admin_sdk(registration_ids, title, body, data=None, image=None):
    if not FIREBASE_ADMIN_AVAILABLE:
        return None

    try:
        init_firebase()

        results = []
        for token in registration_ids:
            try:
                message = messaging.Message(
                    notification=messaging.Notification(
                        title=title,
                        body=body,
                        image=image   # 👈 attach avatar/app logo
                    ),
                    data=data or {},
                    token=token
                )
                response = messaging.send(message)
                results.append({'token': token, 'success': True, 'message_id': response})
            except Exception as e:
                results.append({'token': token, 'success': False, 'error': str(e)})
        return {
            'success': len([r for r in results if r['success']]),
            'failure': len([r for r in results if not r['success']]),
            'results': results
        }

    except Exception:
        return None



def send_firebase_notification(registration_ids, title, body, data=None, image=None):
    """
    Sends a push notification using Firebase Admin SDK if available,
    otherwise falls back to HTTP API.

    Args:
        registration_ids (list): List of FCM registration tokens.
        title (str): Notification title.
        body (str): Notification body.
        data (dict, optional): Additional payload data.

    Returns:
        dict | None: Response from Firebase API if successful, else None.
    """
    if FIREBASE_ADMIN_AVAILABLE:
        logger.info("Using Firebase Admin SDK to send notification")
        response = send_firebase_notification_admin_sdk(registration_ids, title, body, data, image=image)
        if response:
            logger.info("Firebase notification sent successfully")
            return response
    logger.info("Falling back to Firebase HTTP API to send notification")
    return send_firebase_notification_http(registration_ids, title, body, data, image=image)


def send_push_notification(user_id=None, title=None, body=None, data=None):
    """
    Sends a push notification to all devices of a registered user .

    Args:
        user_id (int, optional): Registered user ID.
        title (str, optional): Notification title.
        body (str, optional): Notification body.
        data (dict, optional): Additional payload data.

    Returns:
        dict | None: Firebase API response if successful, else None.
    """
    # Get devices for registered user
    if user_id:
        devices = CustomFCMDevice.objects.filter(user_id=user_id, active=True)
    else:
        devices = []

    # No devices found
    if not devices or (hasattr(devices, "exists") and not devices.exists()):
        return None

    # Collect registration tokens from devices
    registration_tokens = [
        device.registration_id for device in devices if device.registration_id
    ]
    if not registration_tokens:
        return None

    # Send notification to all collected tokens
    return send_firebase_notification(
        registration_ids=registration_tokens,
        title=title or "New message",
        body=body or "You have a new message.",
        data=data or {}
    )

def send_push_notification_to_guest(guest_user=None, title=None, body=None, data=None, image=None):
    """
    Sends a push notification to all devices of a guest user.

    Args:
        guest_user (GuestUser, optional): Guest user instance.
        title (str, optional): Notification title.
        body (str, optional): Notification body.
        data (dict, optional): Additional payload data.

    Returns:
        dict | None: Firebase API response if successful, else None.
    """
    # Get devices for registered user
    if guest_user:
        devices = CustomFCMDevice.objects.filter(device_id=guest_user.device_id, active=True)
    else:
        devices = []

    # No devices found
    if not devices or (hasattr(devices, "exists") and not devices.exists()):
        return None

    # Collect registration tokens from devices
    registration_tokens = [
        device.registration_id for device in devices if device.registration_id
    ]
    if not registration_tokens:
        return None

    # Send notification to all collected tokens
    return send_firebase_notification(
        registration_ids=registration_tokens,
        title=title or "New message",
        body=body or "You have a new message.",
        data=data or {},
        image=image
    )

def upsert_fcm_device_for_user(*, user, registration_token, device_id, device_type):
    """
    Mirror CustomLoginSerializer device logic:
    - Dedup by registration_id (FCM token)
    - Upsert by device_id
    """
    if registration_token:
        dupes = CustomFCMDevice.objects.filter(registration_id=registration_token)
        if dupes.exists():
            primary = dupes.first()
            dupes.exclude(id=primary.id).delete()

    # Attach/update device
    CustomFCMDevice.objects.update_or_create(
        device_id=device_id,
        defaults={
            "type": device_type,
            "registration_id": registration_token,
            "user": user,
            "active": True,
        },
    )


def can_migrate_avatars(user, min_tokens=5):
        # Guests cannot be migrated — they create their own avatars separately
        if isinstance(user, GuestUser):
            return False

        # Not authenticated → no migration
        if not user or not user.is_authenticated:
            return False

        # Always allow first avatar
        avatar_count = Avatar.objects.filter(user=user).count()
        if avatar_count == 0:
            return True

        # Require subscription after first avatar
        if not getattr(user, "isCurrentlyEnabledSubscription", False):
            return False

        # Require tokens
        if user.remaining_tokens < min_tokens:
            return False

        return True

        

class EmailFiler(AutocompleteFilter):
    title = 'USER'
    field_name = 'user'
    
    
class AvatarFilter(AutocompleteFilter):
    title = 'Avatar'
    field_name = 'avatar'

class PersonaTypeFilter(AutocompleteFilter):
    title = 'Persona Type'
    field_name = 'persona_type'
    
class GuestUserFilter(AutocompleteFilter):
    title = 'Guest User'
    field_name = 'guest_user'
    

# utils.py
DEFAULT_USER_SETTINGS = {
    "free_public_avatars": True,
    "free_message_count": 10,
}

def ensure_user_setting_for(subject):
    from .models import GuestUser
    from .models import User
    from .models import UserSetting
    if isinstance(subject, GuestUser):
        qs = UserSetting.objects.all_with_deleted().filter(guest_user=subject)
        kw = {"guest_user": subject}
    elif isinstance(subject, User):
        qs = UserSetting.objects.all_with_deleted().filter(user=subject)
        kw = {"user": subject}
    else:
        raise ValueError("Unsupported subject type")

    setting = qs.first()
    if setting and getattr(setting, "deleted_at", None):
        setting.deleted_at = None
        setting.deleted_by = None
        setting.is_active = True
        setting.free_public_avatars = DEFAULT_USER_SETTINGS["free_public_avatars"]
        setting.free_message_count = DEFAULT_USER_SETTINGS["free_message_count"]
        setting.save(update_fields=[
            "deleted_at", "deleted_by", "is_active",
            "free_public_avatars", "free_message_count",
        ])
    if not setting:
        setting = UserSetting.objects.create(**kw, **DEFAULT_USER_SETTINGS)
    return setting

def settings_to_dict(setting):
    return {
        "free_public_avatars": setting.free_public_avatars,
        "free_message_count": setting.free_message_count,
    }
