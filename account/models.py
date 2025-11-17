from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.contrib.auth.models import PermissionsMixin
from django.contrib.auth.models import UserManager
from django.db import models
from django.utils import timezone
from fcm_django.models import AbstractFCMDevice

from backend import messages
from backend.models import BaseModel
from backend.models import SoftDeletionManager
from backend.models import SoftDeletionModel
from backend.validators import validate_file_extension

from .enum import InterestType


def user_profile_image_upload(instance, filename):
    return f"users/{instance.id}/profile/{filename}"


class CustomUserManager(UserManager, SoftDeletionManager):
    """User manager for all the active users."""

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError(messages.EMAIL_REQUIRED)
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError(messages.SUPERUSER_STAFF_STATUS_REQUIRED)
        if extra_fields.get("is_superuser") is not True:
            raise ValueError(messages.SUPERUSER_STATUS_REQUIRED)

        user = self.create_user(email, password, **extra_fields)
        return user

    def create_google_user(self, email, google_account_id, **user_model_kwargs):
        """Create a google user given an email and google account id"""
        if not email:
            raise ValueError(messages.EMAIL_REQUIRED)
        if not google_account_id:
            raise ValueError(messages.GOOGLE_ACCOUNT_ID_REQUIRED)

        user = self.model(
            email=self.normalize_email(email),
            google_account_id=google_account_id,
            **user_model_kwargs,
        )
        user.set_unusable_password()
        user.save()
        return user
    
    def create_apple_user(self, email=None, apple_account_id=None, full_name="", **extra_fields):
        """
        Create a user who signed up with Apple.
        """
        if not apple_account_id:
            raise ValueError("Apple account ID (sub) is required")
        
        email = self.normalize_email(email) if email else None
        user = self.model(
            email=email,
            apple_account_id=apple_account_id,
            full_name=full_name.strip(),
            **extra_fields,
        )
        user.set_unusable_password()
        user.save()
        return user
    
    def create_fb_user(self, email, **user_model_kwargs):
        """Create a Facebook user given an email"""
        if not email:
            raise ValueError(messages.EMAIL_REQUIRED)
  
        user = self.model(
            email=self.normalize_email(email),
            **user_model_kwargs,
        )
        user.save()
        return user

class GuestUser(SoftDeletionModel):
    """Temporary guest user model for anonymous users"""
    device_id = models.CharField(max_length=255, unique=True, help_text="Unique device identifier")
    device_type = models.CharField(
        max_length=10, 
        choices=[("android", "Android"), ("ios", "iOS"), ("web", "Web")],
        help_text="Type of device"
    )
    is_active = models.BooleanField(default=True, help_text="Whether this guest user is active")
    created_at = models.DateTimeField(auto_now_add=True, help_text="When the guest user was created")
    last_activity = models.DateTimeField(auto_now=True, help_text="Last activity timestamp")
    source = models.CharField(
        max_length=255, 
        null=True, 
        blank=True, 
        help_text="Source of the guest user"
    )
    country = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="Country of the guest user"
    )
    subscription_page_visits = models.PositiveIntegerField(
        default=0,
        help_text="Number of times the guest user visited the subscription plan page."
    )
    last_notified_at = models.DateTimeField(
        null=True, 
        blank=True, 
        help_text="Timestamp of the last push notification sent to this guest user"
    )
    is_interested = models.CharField(
        max_length=10,
        choices=InterestType.choices,
        default=InterestType.FEMALE,
        help_text="Guest interest for filtering avatars."
    )
    class Meta:
        verbose_name = 'Guest User'
        verbose_name_plural = 'Guest Users'
    
    def __str__(self):
        return f"Guest-{self.device_id[:8]}"
    
    @classmethod
    def get_or_create_guest(cls, device_id, device_type):
        """Get existing guest user or create a new one"""
        guest_user, created = cls.objects.get_or_create(
            device_id=device_id,
            defaults={
                'device_type': device_type,
            }
        )
        
        # Update last activity and other fields if user already exists
        if not created:
            guest_user.last_activity = models.functions.Now()
            guest_user.save(update_fields=['last_activity'])

        return guest_user, created


class User(AbstractBaseUser, PermissionsMixin,SoftDeletionModel):
    email = models.EmailField(
        unique=True,
        help_text="The user's email address. Used for login."
    )
    full_name = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="The user's full name."
    )
    google_account_id = models.CharField(
        max_length=50,
        unique=True,
        null=True,
        blank=True,
        help_text="Google account ID for SSO users."
    )
    apple_account_id = models.CharField(
        max_length=255,
        unique=True,
        null=True,
        blank=True,
        help_text="Apple account ID for SSO users."
    )
    profile_image = models.FileField(
        null=True,
        blank=True,
        upload_to=user_profile_image_upload,
        validators=[validate_file_extension],
        help_text="Profile image for the user."
    )
    remember_me = models.BooleanField(
        default=False,
        help_text="User preference for 'Remember Me' functionality."
    )
    tokens = models.IntegerField(
        null=True,
        blank=True,
        help_text="Number of tokens (credits) remaining for the user.",
        default=0
    )
    used_tokens = models.IntegerField(
        null=True,
        blank=True,
        help_text="Total number of tokens (credits) used by the user.",
        default=0
    )
    is_ad_free = models.BooleanField(default=False)  # 👈 flag for ad-free experience

    is_active = models.BooleanField(
        default=True,
        help_text="Designates whether this user should be treated as active."
    )
    is_staff = models.BooleanField(
        default=False,
        help_text="Designates whether the user can log into the admin site."
    )
    date_joined = models.DateTimeField(
        auto_now_add=True,
        help_text="The date and time when the user joined."
    )
    source = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="Source from which the user signed up."
    )
    country = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="Country of the user."
    )
    subscription_page_visits = models.PositiveIntegerField(
        default=0,
        help_text="Number of times the user visited the subscription plan page."
    )
    is_interested = models.CharField(
        max_length=10,
        choices=InterestType.choices,
        default=InterestType.FEMALE,
        help_text="User's interest for filtering avatars."
    )
    
    objects = CustomUserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    def __str__(self):
        return self.email
    
    @property
    def isUserSubscribeOnce(self):
        from transaction.models import Subscription
        """True if the user ever purchased a subscription"""
        return Subscription.objects.filter(user=self).exists()

    @property
    def isCurrentlyEnabledSubscription(self):
        """
        True if the user currently has at least one active subscription
        that has not expired.
        """ 
        from django.utils import timezone

        from transaction.enum import Status
        from transaction.models import Subscription
        return Subscription.objects.filter(
            user=self,
            end_date__gte=timezone.now() 
        ).exists()
    
    @property
    def remaining_tokens(self):
        """Return the number of remaining tokens"""
        return self.tokens - self.used_tokens if self.tokens is not None and self.used_tokens is not None else 0

    
    def update_used_tokens(self, amount: int):
        """
        Update user's token balance and used tokens.
        Positive amount → deduct credits.
        Negative amount → refund credits.
        """
        self.used_tokens += amount
        self.save(update_fields=["used_tokens"])
    
    def renew_tokens(self, new_month_tokens: int):
        # carry forward remaining credits + new credits
        self.tokens = self.remaining_tokens + new_month_tokens
        # reset usage
        self.used_tokens = 0
        self.save(update_fields=["tokens", "used_tokens"])


class UserSetting(BaseModel, SoftDeletionModel):
    user = models.OneToOneField(
        User, related_name="setting",
        on_delete=models.CASCADE, null=True, blank=True
    )
    guest_user = models.OneToOneField(
        GuestUser, related_name="setting",
        null=True, blank=True, on_delete=models.CASCADE
    )
    free_public_avatars = models.BooleanField(
        default=True,
        help_text="Whether to show free public avatars."
    )
    free_message_count = models.IntegerField(
        default=10,
        help_text="Number of free messages allowed per day."
    )
    free_voice_minutes = models.IntegerField(
        default=1,
        help_text="Number of free minutes for voice call"
    )

    def __str__(self):
        return f"Settings for {self.user.email}" if self.user else f"Guest-{self.guest_user.device_id[:8]}"


class CustomFCMDevice(AbstractFCMDevice,BaseModel,SoftDeletionModel):
    # Override the registration_id field to use the correct name
    registration_id = models.TextField(
        verbose_name="FCM registration token",
        blank=True,
        null=True
    )
    
    # Add a token field that maps to registration_id
    @property
    def token(self):
        """Return the registration_id as the token for fcm_django compatibility"""
        return self.registration_id
    
    class Meta(AbstractFCMDevice.Meta):
        verbose_name = "Custom FCM Device"
        verbose_name_plural = "Custom FCM Devices"


class UserReportIssue(BaseModel,SoftDeletionModel):
    user = models.ForeignKey(
        User, related_name="report_issues",
        null=True, blank=True, on_delete=models.SET_NULL
    )
    guest_user = models.ForeignKey(
        GuestUser, related_name="report_issues",
        null=True, blank=True, on_delete=models.SET_NULL
    )
    avatar = models.ForeignKey(
        "personas.Avatar", related_name="report_issues",
        null=True, blank=True, on_delete=models.SET_NULL
    )
    avatar_photo = models.ForeignKey(
        "personas.AvatarPhoto", related_name="report_issues",
        null=True, blank=True, on_delete=models.SET_NULL
    )
    chat = models.ForeignKey(
        "chat.Chat", related_name="report_issues",
        null=True, blank=True, on_delete=models.SET_NULL
    )
    message = models.ForeignKey(
        "chat.Message", related_name="report_issues",
        null=True, blank=True, on_delete=models.SET_NULL)
    
    message_attachment = models.ForeignKey(
        "chat.Attachment", related_name="report_issues",
        null=True, blank=True, on_delete=models.SET_NULL)
    
    issue = models.TextField()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Issue {self.id} by {self.user or self.guest_user or 'Unknown'}"
    


class UserEvent(BaseModel, SoftDeletionModel):
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="events",
        null=True,
        blank=True,
        help_text="The user who triggered the event"
    )
    guest_user = models.ForeignKey(GuestUser, on_delete=models.CASCADE, related_name="events", null=True, blank=True, help_text="The guest user who triggered the event")
    event_type = models.CharField(
        max_length=255,
        help_text="Type of event triggered (e.g., signup_from_subscription)"
    )
    metadata = models.JSONField(
        null=True,
        blank=True,
        help_text="Extra event data from frontend"
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="Timestamp when the event was created"
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user} - {self.event_type}"
    

class UserSummary(User):
    """
    Proxy model for displaying user summary in Django Admin.
    """
    class Meta:
        proxy = True
        verbose_name = "User Summary"
        verbose_name_plural = "User Summary"

