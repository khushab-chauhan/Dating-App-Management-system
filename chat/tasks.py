import logging
import random
from datetime import timedelta

from celery import shared_task
from django.db import close_old_connections, transaction
from django.db.models import Max, Q
from django.utils import timezone

from account.models import User
from account.utils import send_push_notification
from chat.models import Chat, Message
from personas.models import Avatar
from personas.enum import Visibility

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)  # Ensure debug messages are printed


@shared_task(bind=True)
def check_inactive_users_and_send_messages(self):
    """
    Find users who haven't chatted with either a public or private avatar
    in the last 24 hours and send them re-engagement messages using:
    - One private avatar they created.
    - One public avatar they've previously chatted with.
    """
    try:
        threshold_time = timezone.now() - timedelta(hours=24)
        logger.debug(f"Inactivity threshold time: {threshold_time}")

        # 1️⃣ Get all users who have chatted before (so they have chats)
        users_with_chats = User.objects.filter(chats__isnull=False, is_active=True).distinct()

        inactive_user_ids = []

        for user in users_with_chats:
            # Last message timestamp for public avatars
            last_public_msg = (
                Message.objects.filter(
                    chat__user=user,
                    chat__avatar__visibility=Visibility.PUBLIC,
                    avatar_message__isnull=False
                )
                .aggregate(last=Max("created_at"))["last"]
            )

            # Last message timestamp for private avatars
            last_private_msg = (
                Message.objects.filter(
                    chat__user=user,
                    chat__avatar__visibility=Visibility.PRIVATE,
                    avatar_message__isnull=False
                )
                .aggregate(last=Max("created_at"))["last"]
            )

            # Check inactivity condition
            if (
                (not last_public_msg or last_public_msg <= threshold_time) and
                (not last_private_msg or last_private_msg <= threshold_time)
            ):
                inactive_user_ids.append(user.id)

        logger.debug(f"Inactive user IDs: {inactive_user_ids}")

        if not inactive_user_ids:
            logger.debug("No inactive users found.")
            return {"processed_users": 0, "total_messages_sent": 0}

        processed_users = 0
        total_messages_sent = 0

        # 2️⃣ Fetch inactive users
        inactive_users = User.objects.filter(id__in=inactive_user_ids)

        for user in inactive_users:
            close_old_connections()
            logger.debug(f"Processing re-engagement for user: {user.id} ({user.email})")

            with transaction.atomic():
                # 🟢 Select one private avatar created by this user
                private_avatar = (
                    Avatar.objects.filter(
                        chat__user=user,
                        visibility=Visibility.PRIVATE,
                        deleted_at__isnull=True,
                        status='active'
                    )
                    .order_by("?")
                    .first()
                )
                logger.debug(f"Selected private avatar for user {user.id}: {private_avatar.id if private_avatar else 'None'}")

                # 🟢 Select one public avatar they’ve previously chatted with
                public_avatar = (
                    Avatar.objects.filter(
                        chat__user=user,
                        visibility=Visibility.PUBLIC,
                        deleted_at__isnull=True,
                        status='active'
                    )
                    .order_by("?")
                    .first()
                )
                logger.debug(f"Selected public avatar for user {user.id}: {public_avatar.id if public_avatar else 'None'}")

                if not private_avatar and not public_avatar:
                    logger.debug(f"User {user.id} has no eligible private/public avatars for re-engagement.")
                    continue

                # 📨 Send messages via Celery
                if private_avatar:
                    logger.debug(f"Queuing re-engagement message for user {user.id} from private avatar {private_avatar.id}")
                    total_messages_sent += 1
                    send_reengagement_message.delay(user.id, private_avatar.id)
                if public_avatar:
                    logger.debug(f"Queuing re-engagement message for user {user.id} from public avatar {public_avatar.id}")
                    total_messages_sent += 1
                    send_reengagement_message.delay(user.id, public_avatar.id)

                processed_users += 1

        logger.info(f"✅ Processed users: {processed_users}, Total messages sent: {total_messages_sent}")
        return {"processed_users": processed_users, "total_messages_sent": total_messages_sent}

    except Exception as e:
        logger.error(f"❌ Error in check_inactive_users_and_send_messages: {e}")
        raise


@shared_task(bind=True)
def send_reengagement_message(self, user_id, avatar_id):
    from chat.consumers import generate_reengagement_message

    try:
        user = User.objects.get(id=user_id)
        avatar = Avatar.objects.get(id=avatar_id)
        logger.debug(f"Sending message to user {user.id} from avatar {avatar.id}")

        chat, _ = Chat.objects.get_or_create(
            user=user,
            avatar=avatar,
            defaults={'country': getattr(user, 'country', None)}
        )

        ai_message = generate_reengagement_message(avatar, chat)
        if not ai_message:
            logger.warning(f"No AI message generated for user {user.id}, avatar {avatar.id}")
            return {'status': 'failed', 'reason': 'empty_message'}

        message = Message.objects.create(chat=chat, avatar_message=ai_message)
        chat.last_message = message
        chat.save(update_fields=['last_message', 'updated_at'])

        send_push_notification(
            user_id=user.id,
            title=avatar.name,
            body=ai_message[:100],
            data={
                "chat_id": str(chat.chat_id),
                "message_id": str(message.id),
                "avatar_id": str(avatar.id),
                "type": "reengagement",
            }
        )

        logger.info(f"Sent message to user {user.id} from avatar {avatar.id}")
        return {'status': 'success', 'user_id': user_id, 'avatar_id': avatar_id}

    except Exception as e:
        logger.error(f"Reengagement failed for user {user_id}, avatar {avatar_id}: {e}", exc_info=True)
        raise



def get_one_or_two_avatars(private_avatars, public_avatars):
    """
    Select avatars for messaging:
    - If private avatars exist, pick 1.
    - If public avatars exist, pick 1.
    - If no public avatars, just return the private one.
    """
    selected_avatars = []

    if private_avatars:
        selected_avatars.append(random.choice(private_avatars))

    if public_avatars:
        selected_avatars.append(random.choice(public_avatars))

    return selected_avatars

