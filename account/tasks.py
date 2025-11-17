# tasks.py
import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db.models import Max
from django.utils import timezone

from .models import GuestUser
from .models import UserEvent
from .utils import send_push_notification_to_guest

logger = logging.getLogger(__name__)  # logger for this module

INACTIVE_GUEST_NOTIFICATION_TITLE = "Hey there 👋"
INACTIVE_GUEST_NOTIFICATION_BODY = (
    "We miss you! Come back and check out our exciting features."
)


from personas.models import GuestAvatarMapping


def get_guest_avatar_id(guest):
    """
    Safely return the most recent avatar_id for a guest user via GuestAvatarMapping.
    Returns None if no avatar found.
    """
    try:
        mapping = (
            GuestAvatarMapping.objects
            .filter(user=guest)
            .order_by("-created_at")  # latest mapping
            .first()
        )
        if mapping:
            return str(mapping.avatar_id)
    except Exception as e:
        logger.exception("Error fetching avatar for GuestUser id=%s: %s", guest.id, e)

    return None


def get_guest_avatar_info(guest):
    """
    Returns dict with avatar_id and cover_image_url if available, else None + fallback logo.
    """
    try:
        mapping = (
            GuestAvatarMapping.objects
            .filter(user=guest)
            .select_related("avatar")
            .order_by("-created_at")
            .first()
        )
        if mapping and mapping.avatar:
            try:
                if hasattr(mapping.avatar, "cover_image_url"):
                    cover_image_url = mapping.avatar.cover_image_url
                elif hasattr(mapping.avatar, "cover_image"):
                    cover_image_url = mapping.avatar.cover_image.url if mapping.avatar.cover_image else None
            except Exception:
                cover_image_url = None
            return {
                "id": str(mapping.avatar.id),
                "cover_image": cover_image_url
            }
    except Exception as e:
        logger.exception("Error fetching avatar for GuestUser id=%s: %s", guest.id, e)

    # fallback → no avatar
    return {"id": None, "cover_image": f"{settings.BE_DOMAIN}/static/images/logo.png"}


@shared_task
def send_inactive_guest_notifications():
    """
    Runs every hour:
    - Finds guest users whose last event was >= 48h ago
    - Sends a push notification if not already sent
    """
    cutoff = timezone.now() - timedelta(hours=48)
    logger.info("Starting inactive guest notification job. Cutoff: %s", cutoff)

    # Step 1: Last event per guest
    guest_last_events = (
        UserEvent.objects
        .filter(guest_user__isnull=False)  # Only guests
        .values("guest_user_id")
        .annotate(last_event=Max("created_at"))
    )
    logger.debug("Fetched last events for %s guests", len(guest_last_events))

    # Step 2: Find inactive guests
    inactive_guests = [
        e["guest_user_id"]
        for e in guest_last_events
        if e["last_event"] <= cutoff
    ]
    logger.info("Found %s inactive guests (>=48h since last event)", len(inactive_guests))

    notified = []
    inactive_guest_users = GuestUser.objects.filter(id__in=inactive_guests)
    for guest in inactive_guest_users:
        try:
            logger.info("Processing GuestUser id=%s", guest.id)

            # Prevent duplicate notifications
            if guest.last_notified_at and guest.last_notified_at > cutoff:
                logger.info(
                    "Skipping GuestUser id=%s (already notified at %s)",
                    guest.id,
                    guest.last_notified_at,
                )
                continue

            # Send push
            avatar_info = get_guest_avatar_info(guest)

            send_push_notification_to_guest(
                guest_user=guest,
                title=INACTIVE_GUEST_NOTIFICATION_TITLE,
                body=INACTIVE_GUEST_NOTIFICATION_BODY,
                data={
                    "type": "reengagement",
                    "guest": "true",
                    "click_action": "NOTIFICATION_CLICK_ACTION",
                    "avatar_id": avatar_info["id"] or "",
                },
                image=avatar_info["cover_image"],  # goes into FCM "notification.image"
            )
            logger.info("Push notification sent to GuestUser id=%s", guest.id)

            # Update last_notified_at if field exists
            guest.last_notified_at = timezone.now()
            guest.save(update_fields=["last_notified_at"])
            logger.debug("Updated last_notified_at for GuestUser id=%s", guest.id)

            notified.append(guest.id)

        except GuestUser.DoesNotExist:
            logger.warning("GuestUser id=%s not found in DB (skipping)", guest.id)
            continue
        except Exception as e:
            logger.exception("Error while notifying GuestUser id=%s: %s", guest.id, e)

    logger.info(
        "Inactive guest notification job finished. Checked=%s, Notified=%s",
        len(guest_last_events),
        len(notified),
    )

    return {"inactive_guests_checked": len(guest_last_events), "notified_guests": notified}
