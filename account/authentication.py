import logging
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication

from account.models import GuestUser

logger = logging.getLogger(__name__)  # ✅ module-level logger

User = get_user_model()


class GuestAndUserJWTAuthentication(JWTAuthentication):
    def get_user(self, validated_token):
        user_type = validated_token.get("user_type")
        user_id = validated_token.get("user_id")

        logger.info(
            "JWT Authentication attempt: user_type=%s, user_id=%s",
            user_type, user_id
        )

        if not user_id:
            logger.warning("JWT token is missing 'user_id' claim.")
            raise AuthenticationFailed("Token missing user_id")

        if user_type == "guest":
            try:
                guest_user = GuestUser.objects.get(id=user_id)
                logger.info("Guest user %s authenticated successfully", guest_user.id)
                return guest_user
            except GuestUser.DoesNotExist:
                logger.error("Guest user with id %s not found", user_id)
                raise AuthenticationFailed("Guest user not found")

        try:
            user = User.objects.get(id=user_id)
            logger.info("User %s authenticated successfully", user.id)
            return user
        except User.DoesNotExist:
            logger.error("User with id %s not found", user_id)
            raise AuthenticationFailed("User not found")


class SafeJWTAuthentication(JWTAuthentication):
    def get_user(self, validated_token):
        try:
            logger.info("SafeJWTAuthentication: validating token claims.")
            user = super().get_user(validated_token)
            logger.info("SafeJWTAuthentication: user %s authenticated successfully", user.id)
        except AuthenticationFailed as exc:
            logger.warning("SafeJWTAuthentication failed: user not found. Token=%s", validated_token)
            raise AuthenticationFailed(
                _("Your account no longer exists or has been deleted."),
                code="user_deleted"
            ) from exc
        except Exception as exc:
            logger.exception("Unexpected error during SafeJWTAuthentication.")
            raise AuthenticationFailed(
                _("Something went wrong during authentication. Please try logging in again."),
                code="auth_error"
            ) from exc

        if not user or not user.is_active:
            logger.warning(
                "SafeJWTAuthentication: inactive or missing user. user=%s",
                getattr(user, "id", None)
            )
            raise AuthenticationFailed(
                _("Your account is deactivated or logged out. Please log in again."),
                code="user_inactive"
            )

        return user
