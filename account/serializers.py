import logging
import secrets
import string

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.tokens import AccessToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.tokens import TokenError

from account.utils import send_password_reset_email
from backend import messages
from chat.models import Message
from transaction.enum import Status
from transaction.models import Subscription

from .enum import InterestType
from .models import CustomFCMDevice
from .models import GuestUser
from .models import User
from .models import UserEvent
from .models import UserReportIssue
from .tokens import CustomRefreshToken

activity_logger = logging.getLogger(__name__)


class GuestLoginSerializer(serializers.Serializer):
    """Serializer for guest user login"""
    device_id = serializers.CharField(
        max_length=255,
        required=False,
        help_text="Unique device identifier"
    )
    device_type = serializers.ChoiceField(
        choices=[("android", "Android"), ("ios", "iOS"), ("web", "Web")],
        required=True,
        help_text="Type of device"
    )
    fcm_token = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="FCM registration token for push notifications"
    )
    is_interested = serializers.ChoiceField(
        choices=InterestType.choices,
        required=False,
        help_text="Guest interest for filtering avatars."
    )

    def validate_device_id(self, value):
        """Validate device ID format"""
        if not value or len(value.strip()) < 8:
            raise serializers.ValidationError("Device ID must be at least 8 characters long")
        return value.strip()

    def create(self, validated_data):
        """Create or get guest user and generate tokens"""
        request = self.context.get('request')
        device_type = validated_data.get('device_type')
        device_id = validated_data.get('device_id')
        
        if device_type == 'web' :
            raise serializers.ValidationError({"device_type": "This device type is not supported."})

        created = False
        # Get or create guest user (with soft-delete handling)
        guest_user = GuestUser.objects.all_with_deleted().filter(
            device_id=validated_data["device_id"],
            device_type=validated_data["device_type"],
        ).first()

        if guest_user:
            if guest_user.deleted_at:
                # 🔥 Restore soft-deleted guest
                guest_user.deleted_at = None
                guest_user.deleted_by = None
                guest_user.is_active = True
                guest_user.is_interested = validated_data.get('is_interested')
                guest_user.save(update_fields=["deleted_at", "deleted_by", "is_active","is_interested"])
            else:
                # Update is_interested if provided for existing active guest
                if 'is_interested' in validated_data:
                    guest_user.is_interested = validated_data['is_interested']
                    guest_user.save(update_fields=["is_interested"])
        else:
            # 🔥 Create new guest
            guest_user = GuestUser.objects.create(
                device_id=validated_data["device_id"],
                device_type=validated_data["device_type"],
                is_interested=validated_data.get('is_interested', InterestType.BOTH)
            )
            created = True

        # Generate JWT tokens for guest user
        refresh = CustomRefreshToken.for_user(guest_user)

        # Store FCM device info if provided
        registration_token = validated_data.get('fcm_token')
        device_id = validated_data.get('device_id')
        device_type = validated_data.get('device_type')

        print(f"Registration token: {registration_token}")

        # Clean up duplicates for this registration_id (if any)
        if registration_token:
            dupes = CustomFCMDevice.objects.filter(registration_id=registration_token)
            if dupes.exists():
                primary = dupes.first()
                dupes.exclude(id=primary.id).delete()

        # Always update_or_create by device_id
        device, _ = CustomFCMDevice.objects.update_or_create(
            device_id=device_id,
            defaults={
                "type": device_type,
                "registration_id": registration_token,
                "user": None,
                "active": True,
            },
        )

        return {
            'guest_user': guest_user,
            'refresh': str(refresh),
            'access': str(refresh.access_token),
            'created': created
        }


class WebGuestLoginSerializer(serializers.Serializer):
    """Serializer for web-based guest login using IP address as device ID."""
    fcm_token = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="FCM registration token for push notifications"
    )
    is_interested = serializers.ChoiceField(
        choices=InterestType.choices,
        required=False,
        help_text="Guest interest for filtering avatars."
    )
    

    def create(self, validated_data):
        """Create or get guest user and generate tokens."""
        request = self.context.get('request')
        
        # Extract IP from 'x-forwarded-for' or fallback to remote address
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip_address = x_forwarded_for.split(',')[0]
        else:
            ip_address = request.META.get('REMOTE_ADDR')

        if not ip_address:
            raise serializers.ValidationError("Could not determine client IP address.")

        device_id = ip_address
        device_type = "web"
        created = False

        # Get or create guest user
        guest_user = GuestUser.objects.all_with_deleted().filter(
            device_id=device_id,
            device_type=device_type,
        ).first()

        if guest_user:
            if guest_user.deleted_at:
                guest_user.deleted_at = None
                guest_user.deleted_by = None
                guest_user.is_active = True
                guest_user.is_interested = validated_data.get('is_interested')
                guest_user.save(update_fields=["deleted_at", "deleted_by", "is_active","is_interested"])
            else:
                if validated_data.get('is_interested'):
                    guest_user.is_interested = validated_data.get('is_interested')
                    guest_user.save(update_fields=['is_interested'])
            guest_user.save(update_fields=["deleted_at", "deleted_by", "is_active"])
        else:
            guest_user = GuestUser.objects.create(
                device_id=device_id,
                device_type=device_type,
                is_interested=validated_data.get('is_interested', InterestType.FEMALE)  # Use default
            )
            created = True

        # Generate JWT tokens
        refresh = CustomRefreshToken.for_user(guest_user)

        # Store FCM device info if provided
        registration_token = validated_data.get('fcm_token')
        if registration_token:
            CustomFCMDevice.objects.update_or_create(
                device_id=device_id,
                defaults={
                    "type": device_type,
                    "registration_id": registration_token,
                    "user": None,
                    "active": True,
                },
            )

        return {
            'guest_user': guest_user,
            'refresh': str(refresh),
            'access': str(refresh.access_token),
            'created': created
        }


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True)
    fcm_token = serializers.CharField(write_only=True, required=False)
    device_type = serializers.ChoiceField(
        choices=["android", "ios", "web"], write_only=True, required=True
    )
    device_id = serializers.CharField(write_only=True, required=False)
    full_name = serializers.CharField(required=True)

    def validate(self, data):
        device_type = data.get('device_type')
        device_id = data.get('device_id')
        if device_type in ['android', 'ios']:
            if not device_id:
                raise serializers.ValidationError({"device_id": "Device ID is required for android or ios."})
        return data

    class Meta:
        model = User
        fields = [
            "email",
            "password",
            "full_name",
            "fcm_token",
            "device_type",
            "device_id",
            "profile_image",
            "is_interested",
            "is_ad_free",
        ]

    def validate_password(self, value):
        validate_password(value)
        return value

    @transaction.atomic
    def create(self, validated_data):
        password = validated_data.pop("password")
        email = validated_data.pop("email").lower().strip()
        request = self.context.get("request")
        source = getattr(request, "source", None)
        if source:
            validated_data["source"] = source
            
        registration_token = validated_data.pop("fcm_token", None)
        device_type = validated_data.pop("device_type", None)
        device_id = validated_data.pop("device_id", None)

        # Automatically set is_interested from guest model if not provided
        if 'is_interested' not in validated_data and device_id:
            guest_user = GuestUser.objects.filter(device_id=device_id).first()
            if guest_user:
                validated_data['is_interested'] = guest_user.is_interested

        # Check if a soft-deleted user exists with the same email
        user = User.objects.all_with_deleted().filter(email=email).first()
        if user:
            if user.deleted_at is not None:
                # Reactivate the soft-deleted user (only the user object)
                user.deleted_at = None
                user.deleted_by = None
                user.is_active = True
                user.tokens = 0
                user.used_tokens = 0
                user.set_password(password)  # Update password
                for k, v in validated_data.items():
                    setattr(user, k, v)
                user.save(update_fields=["deleted_at", "deleted_by", "is_active", "password", "tokens", "used_tokens", *validated_data.keys()])
                return user
            else:
                raise serializers.ValidationError({"email": "This email is already registered."})

        # Create a new user if no soft-deleted user exists
        user = User(email=email, **validated_data)
        user.set_password(password)
        user.save()

        # Clean up duplicates for this registration_id
        if registration_token:
            dupes = CustomFCMDevice.objects.filter(registration_id=registration_token)
            if dupes.exists():
                primary = dupes.first()
                dupes.exclude(id=primary.id).delete()

        # Attach device to user
        CustomFCMDevice.objects.update_or_create(
            device_id=device_id,
            defaults={
                "type": device_type,
                "registration_id": registration_token,
                "user": user,
                "active": True,
            },
        )

        return user


class UserDetailSerializer(serializers.ModelSerializer):
    isUserSubscribeOnce = serializers.ReadOnlyField()
    isCurrentlyEnabledSubscription = serializers.ReadOnlyField()
    tokens = serializers.SerializerMethodField()
    total_tokens = serializers.SerializerMethodField()
    user_type = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "full_name", "email", "date_joined", "is_interested","profile_image", "tokens", "total_tokens", "isUserSubscribeOnce", "isCurrentlyEnabledSubscription", "is_ad_free", "user_type"]

    def get_tokens(self, obj):
        return obj.remaining_tokens
    
    def get_total_tokens(self, obj):
        return obj.tokens

    def get_user_type(self, obj):
        return "user"

class UserLoginSerializer(UserDetailSerializer):
    profile_image = serializers.SerializerMethodField()
    isUserSubscribeOnce = serializers.ReadOnlyField()
    isCurrentlyEnabledSubscription = serializers.ReadOnlyField()
    active_subscription_detail = serializers.SerializerMethodField()
    tokens = serializers.SerializerMethodField()
    total_tokens = serializers.SerializerMethodField()
    free_public_avatars = serializers.SerializerMethodField()
    is_subscription_active = serializers.SerializerMethodField()
    user_type = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "full_name", "email", "date_joined", "profile_image", "tokens", "isUserSubscribeOnce", "isCurrentlyEnabledSubscription", "active_subscription_detail", "total_tokens", "user_type", "free_public_avatars", "is_ad_free", "is_subscription_active"]

    def get_tokens(self, obj):
        return obj.remaining_tokens
    
    def get_total_tokens(self, obj):
        return obj.tokens

    def get_profile_image(self, obj):
        if not obj.profile_image:
            return None
        url = obj.profile_image.url
        request = self.context.get("request")
        if request:
            return request.build_absolute_uri(url)
        # fallback if no request in context
        return f"{settings.BE_DOMAIN.rstrip('/')}{url}"
    
    def get_user_type(self, obj):
        return "user"

    def get_free_public_avatars(self, obj):
        if not getattr(obj, "setting", None):
            return False
        return getattr(obj.setting, "free_public_avatars", False)

    def get_active_subscription_detail(self, obj):
        PLAN_MAP = {
            "monthly": {"android": "1-month-plan", "ios": "1_monthly_plan"},
            "quarterly": {"android": "quarterly-plan", "ios": "3_monthly_plan"},
            "yearly": {"android": "annually-plan", "ios": "1_yearly_plan"},
        }

        def get_product_id(plan_name: str, platform: str) -> str | None:
            """Return the corresponding product ID from the given plan name and platform."""
            return PLAN_MAP.get(plan_name, {}).get(platform)

        # Only show details if subscription is enabled
        if getattr(obj, "isCurrentlyEnabledSubscription", False):
            active_subscription = (
                obj.subscription_set.filter(end_date__gte=timezone.now()).first()
            )

            if active_subscription:
                product_id = active_subscription.product_id
                platform = active_subscription.platform

                return {
                    "id": str(active_subscription.id),
                    "plan_name": active_subscription.plan,
                    "start_date": active_subscription.start_date,
                    "end_date": active_subscription.end_date,
                    "is_active": True,
                    "price": active_subscription.price,
                    "credit": active_subscription.credit,
                    "android_product_id": get_product_id(active_subscription.plan, platform="android"),
                    "ios_product_id": get_product_id(active_subscription.plan, platform="ios"),
                    "platform": platform,
                    "auto_renewing": active_subscription.auto_renewing,
                }

        return {}


    def get_is_subscription_active(self, obj):
        return Subscription.objects.filter(
            user=obj, status=Status.ACTIVE, end_date__gte=timezone.now()
        ).exists()


class CustomLoginSerializer(TokenObtainPairSerializer):
    fcm_token = serializers.CharField(write_only=True, required=False)
    device_id = serializers.CharField(write_only=True, required=False)
    device_type = serializers.ChoiceField(
        choices=["android", "ios", "web"], write_only=True, required=True
    )

    def validate(self, attrs):
        device_type = attrs.get('device_type')
        device_id = attrs.get('device_id')
        if device_type in ['android', 'ios']:
            if not device_id:
                raise serializers.ValidationError({"device_id": "Device ID is required for android or ios."})

        data = super().validate(attrs)
        user = self.user
        registration_token = attrs.get("fcm_token")
        device_id = attrs.get("device_id")
        device_type = attrs.get("device_type")

        # Clean up duplicates for this registration_id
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

        return data


class UserProfileEditSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["full_name", "profile_image"]


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(
        write_only=True,
        required=True,
        error_messages={
            "required": messages.OLD_PASSWORD_REQUIRED,
            "blank": messages.OLD_PASSWORD_BLANK,
        },
    )
    new_password = serializers.CharField(
        write_only=True,
        required=True,
        error_messages={
            "required": messages.NEW_PASSWORD_REQUIRED,
            "blank": messages.NEW_PASSWORD_BLANK,
        },
    )
    confirm_new_password = serializers.CharField(
        write_only=True,
        required=True,
        error_messages={
            "required": messages.CONFIRM_NEW_PASSWORD_REQUIRED,
            "blank": messages.CONFIRM_NEW_PASSWORD_BLANK,
        },
    )

    def validate_new_password(self, value):
        validate_password(value)  # Django's validators
        return value

    def validate(self, attrs):
        user = self.context["request"].user

        if not user.check_password(attrs["old_password"]):
            raise serializers.ValidationError(
                {"old_password": [messages.WRONG_OLD_PASSWORD]}
            )

        if attrs["new_password"] != attrs["confirm_new_password"]:
            raise serializers.ValidationError(
                {"confirm_new_password": [messages.PASSWORDS_DO_NOT_MATCH]}
            )
        if attrs["old_password"] == attrs["new_password"]:
            raise serializers.ValidationError(
                {"new_password": [messages.NEW_PASSWORD_SAME_AS_OLD]}
            )

        return attrs

    def save(self, **kwargs):
        user = self.context["request"].user
        user.set_password(self.validated_data["new_password"])
        user.save()
        return user


class ResetPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value):
        # Optional: do not leak which emails exist
        self.user = User.objects.filter(email=value.lower().strip()).first()
        return value

    def generate_temp_password(self, length=10):
        chars = string.ascii_letters + string.digits
        return ''.join(secrets.choice(chars) for _ in range(length))

    def save(self, **kwargs):
        if not self.user:
            return None  # silent no-op

        new_password = self.generate_temp_password()
        self.user.set_password(new_password)
        self.user.save()

        send_password_reset_email(self.user, new_password)
        # Return the new password in response
        return {
            "email": self.user.email
        }


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True)
    confirm_new_password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        token = attrs["token"]
        try:
            payload = AccessToken(token)
        except TokenError:
            raise serializers.ValidationError(
                {"token": [messages.INVALID_OR_EXPIRED_TOKEN]}
            )

        user_id = payload.get("user_id")
        user = User.objects.filter(pk=user_id, is_active=True).first()
        if not user:
            raise serializers.ValidationError(
                {"token": [messages.INVALID_OR_EXPIRED_TOKEN]}
            )

        if attrs["new_password"] != attrs["confirm_new_password"]:
            raise serializers.ValidationError(
                {"confirm_new_password": [messages.PASSWORDS_DO_NOT_MATCH]}
            )

        # prevent reusing old password
        if user.check_password(attrs["new_password"]):
            raise serializers.ValidationError(
                {"new_password": [messages.NEW_PASSWORD_MUST_DIFFER]}
            )

        validate_password(attrs["new_password"], user=user)
        attrs["user"] = user
        return attrs

    def save(self, **kwargs):
        user = self.validated_data["user"]
        user.set_password(self.validated_data["new_password"])
        user.save()
        return user

class MixedTokenRefreshSerializer(serializers.Serializer):
    refresh = serializers.CharField()

    def validate(self, attrs):
        refresh_token = attrs.get("refresh")
        activity_logger.info("Token refresh attempt started.")

        try:
            self.token = RefreshToken(refresh_token)
            activity_logger.debug("Refresh token parsed successfully.")
        except TokenError:
            activity_logger.warning("Invalid or expired refresh token: %s", refresh_token)
            raise serializers.ValidationError("Invalid or expired refresh token")

        user_id = self.token.get("user_id")
        user_type = self.token.get("user_type", "user")  # default normal user
        activity_logger.info("Parsed token: user_id=%s, user_type=%s", user_id, user_type)

        if not user_id:
            activity_logger.error("Invalid token: missing user_id.")
            raise serializers.ValidationError("Invalid token: missing user_id")

        if user_type == "guest":
            if not GuestUser.objects.filter(id=user_id).exists():
                activity_logger.error("Guest user %s not found.", user_id)
                raise serializers.ValidationError("Guest user not found.")
            activity_logger.info("Guest user %s validated successfully.", user_id)
        else:
            UserModel = get_user_model()
            if not UserModel.objects.filter(id=user_id).exists():
                activity_logger.error("Registered user %s not found.", user_id)
                raise serializers.ValidationError("User not found.")
            activity_logger.info("Registered user %s validated successfully.", user_id)

        # If valid → return a fresh access token
        access_token = str(self.token.access_token)
        activity_logger.info("New access token generated for user_id=%s.", user_id)

        return {
            "access": access_token,
            "refresh": str(self.token)  # optional: return refresh back
        }


class UserReportIssueSerializer(serializers.ModelSerializer):
    message_id = serializers.PrimaryKeyRelatedField(
        source="message",  # still stores in `message` FK field
        queryset=Message.objects.all(),
        required=False,
        allow_null=True
    )

    class Meta:
        model = UserReportIssue
        fields = [
            "id",
            "user",
            "guest_user",
            "avatar",
            "avatar_photo",
            "chat",
            "message_id",          # renamed for API
            "message_attachment",
            "issue",
            "created_at",
        ]
        read_only_fields = ["id", "created_at", "user", "guest_user"]


class GoogleSignInSerializer(serializers.Serializer):
    token = serializers.CharField()
    fcm_token = serializers.CharField(required=False, allow_blank=True)
    device_id = serializers.CharField(required=False)
    device_type = serializers.ChoiceField(choices=["android", "ios", "web"], required=True)

    def validate(self, data):
        device_type = data.get('device_type')
        device_id = data.get('device_id')
        if device_type in ['android', 'ios']:
            if not device_id:
                raise serializers.ValidationError({"device_id": "Device ID is required for android or ios."})
        return data

class FacebookSignInSerializer(serializers.Serializer):
    token = serializers.CharField()
    fcm_token = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    device_id = serializers.CharField(required=False)
    device_type = serializers.ChoiceField(choices=["ios", "android", "web"], required=True)

    def validate(self, data):
        device_type = data.get('device_type')
        device_id = data.get('device_id')
        if device_type in ['android', 'ios']:
            if not device_id:
                raise serializers.ValidationError({"device_id": "Device ID is required for android or ios."})
        return data

class AppleSignInSerializer(serializers.Serializer):
    identity_token = serializers.CharField()
    fcm_token = serializers.CharField(required=False, allow_blank=True)
    device_id = serializers.CharField(required=False)
    device_type = serializers.ChoiceField(choices=["android", "ios", "web"], required=True)

    def validate(self, data):
        device_type = data.get('device_type')
        device_id = data.get('device_id')
        if device_type in ['android', 'ios']:
            if not device_id:
                raise serializers.ValidationError({"device_id": "Device ID is required for android or ios."})
        return data


class UserEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserEvent
        fields = ["id", "event_type", "metadata", "created_at"]
        read_only_fields = ["id", "created_at"]