import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from account.models import GuestUser
from account.models import User
from backend.models import BaseModel,SoftDeletionModel

from .enum import Character
from .enum import ImageGenerationStatus
from .enum import ImageGenerator
from .enum import InputType
from .enum import Status
from .enum import Visibility


def trait_group_upload(instance, filename):
    return f"traits/groups/{instance.id}/{filename}"


def trait_option_upload(instance, filename):
    return f"traits/options/{instance.id}/{filename}"


def trait_option_voice_upload(instance, filename):
    return f"traits/options/{instance.id}/voice/{filename}"


def avatar_photo_upload(instance, filename):
    return f"avatars/{instance.avatar_id}/{uuid.uuid4()}_{filename}"


def avatar_cover_upload(instance, filename):
    return f"avatars/cover/{instance.id}/{uuid.uuid4()}_{filename}"


class PersonaType(BaseModel,SoftDeletionModel):
    """Model representing a persona type (e.g., 'girlfriend', 'boyfriend')."""

    code = models.SlugField(
        max_length=50,
        unique=True,
        help_text=_(
            "A unique code for the persona type, e.g., 'girlfriend', 'boyfriend'."
        ),
    )
    label = models.CharField(
        max_length=100, help_text=_("The display name for the persona type.")
    )
    active = models.BooleanField(
        default=True,
        help_text=_("Whether this persona type is available for selection."),
    )

    def __str__(self):
        return self.label

    class Meta:
        verbose_name = "Person Type"
        verbose_name_plural = "Person Types"


class TraitGroup(BaseModel,SoftDeletionModel):
    """Model representing a group of traits for a persona type (e.g., 'age', 'face_style')."""

    persona_type = models.ForeignKey(
        PersonaType,
        on_delete=models.CASCADE,
        related_name="trait_groups",
        help_text=_("The persona type this trait group belongs to."),
    )
    key = models.SlugField(
        max_length=50,
        help_text=_(
            "A unique key for the trait group within its persona type, e.g., 'age', 'face_style'."
        ),
    )
    label = models.CharField(
        max_length=100, help_text=_("The display name for the trait group.")
    )
    description = models.TextField(
        blank=True,
        null=True,
        help_text=_("A detailed description of what this trait group represents."),
    )
    sort_order = models.PositiveIntegerField(
        default=0, help_text=_("The order in which this group should be displayed.")
    )
    input_type = models.CharField(
        max_length=20,
        choices=InputType.choices,
        default=InputType.SINGLE,
        help_text=_(
            "The type of input control to use in the UI (e.g., single choice, multiple choice, slider)."
        ),
    )
    is_required = models.BooleanField(
        default=True,
        help_text=_("Whether the user must make a selection for this trait group."),
    )
    min_select = models.PositiveIntegerField(
        default=0,
        help_text=_(
            "The minimum number of options the user must select (if multi-select)."
        ),
    )
    max_select = models.PositiveIntegerField(
        default=1, help_text=_("The maximum number of options the user can select.")
    )
    min_value = models.FloatField(
        null=True,
        blank=True,
        help_text=_("The minimum value for a scale/slider input type."),
    )
    max_value = models.FloatField(
        null=True,
        blank=True,
        help_text=_("The maximum value for a scale/slider input type."),
    )
    step = models.FloatField(
        null=True,
        blank=True,
        help_text=_("The increment step for a scale/slider input type."),
    )
    active = models.BooleanField(
        default=True, help_text=_("Whether this trait group is currently in use.")
    )
    image = models.ImageField(
        upload_to=trait_group_upload,
        blank=True,
        null=True,
        help_text=_("An optional image representing this trait group."),
    )

    class Meta:
        verbose_name = "Category"
        verbose_name_plural = "Categories"
        constraints = [
            models.UniqueConstraint(
                fields=["persona_type", "key"], name="uniq_traitgroup_persona_key"
            )
        ]
        ordering = ("sort_order", "id")

    def __str__(self):
        return f"{self.persona_type.label} - {self.label}"


class TraitOption(BaseModel,SoftDeletionModel):
    """Model representing an option within a trait group (e.g., '18-22: Fresh & Fun')."""

    trait_group = models.ForeignKey(
        TraitGroup,
        on_delete=models.CASCADE,
        related_name="options",
        help_text=_("The trait group this option belongs to."),
    )
    key = models.SlugField(
        max_length=50,
        help_text=_(
            "A unique key for this option within its group, e.g., 'age001', 'face003'."
        ),
    )
    label = models.CharField(
        max_length=120, help_text=_("The display name for this option.")
    )
    image = models.ImageField(
        upload_to=trait_option_upload,
        blank=True,
        null=True,
        help_text=_("An optional image representing this trait option."),
    )
    prompt = models.TextField(
        blank=True,
        null=True,
        help_text=_(
            "A prompt or description for this option (e.g., for image options)."
        ),
    )
    audio = models.FileField(
        upload_to=trait_option_voice_upload,
        blank=True,
        null=True,
        help_text=_(
            "An optional audio file associated with this option (e.g., for voice options)."
        ),
    )
    active = models.BooleanField(
        default=True,
        help_text=_("Whether this trait option is available for selection."),
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trait_group", "key"], name="uniq_traitoption_group_key"
            )
        ]

    def __str__(self):
        return self.label

    def save(self, *args, **kwargs):
        # If someone saves from outside admin, created_by may still be None.
        # You can skip here, or use a threadlocal to get the current user.
        super().save(*args, **kwargs)


class Avatar(BaseModel,SoftDeletionModel):
    """Model representing a user-created avatar with persona, traits, and options."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="avatars",
    )
    character = models.CharField(
        max_length=50,
        choices=Character.choices,
        default=Character.CASUAL,
        help_text="Which character this avatar represents",
    )
    image_generator = models.CharField(
        max_length=50,
        choices=ImageGenerator.choices,
        default=ImageGenerator.DEFAULT,
        help_text="Which image generation style to use",
    )
    cover_image = models.ImageField(
        upload_to=avatar_cover_upload,
        null=True,
        blank=True,
        help_text=_(
            "Primary/hero image shown for the avatar (profile card, list thumbnail)."
        ),
    )
    visibility = models.CharField(
        max_length=10,
        choices=Visibility.choices,
        default=Visibility.PUBLIC,
        help_text=_("Controls whether this avatar is visible to others or private to the user."),
    )

    description = models.TextField(
        blank=True,
        null=True,
        help_text=_("Long bio/summary displayed on the avatar detail screen."),
    )
    persona_type = models.ForeignKey(
        PersonaType,
        on_delete=models.PROTECT,
        help_text=_(
            "The persona type of this avatar. Protected to prevent deletion of types in use."
        ),
    )
    name = models.CharField(
        max_length=120,
        blank=True,
        null=True,
        help_text=_("A custom name for the avatar, given by the user."),
    )
    voice_option = models.ForeignKey(
        TraitOption,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="voice_for_avatars",
        help_text=_(
            "The selected voice for this avatar. Must be a TraitOption from a 'voice' TraitGroup."
        ),
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
        help_text=_("The current status of the avatar (e.g., active, archived)."),
    )
    dummy_image_data = models.JSONField(
        blank=True,
        null=True,
        default=dict,
        help_text=_("Stores dummy image assignment {cover_image: str, photos: list[str]}"),
    )
    country = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="Country of the avatar's creator.",
    )

    def __str__(self):
        return f'{self.name or "Avatar"}'


class AvatarPhoto(BaseModel,SoftDeletionModel):
    """Model representing a photo associated with an avatar."""

    avatar = models.ForeignKey(
        Avatar,
        on_delete=models.CASCADE,
        related_name="photos",
        help_text=_("The avatar this photo belongs to."),
    )
    image = models.ImageField(
        upload_to=avatar_photo_upload,
        blank=True,
        null=True,
        help_text=_("Uploaded image file stored locally (use this OR image_url)."),
    )
    is_dummy = models.BooleanField(
        default=False,
        help_text=_("Whether this photo is a dummy image used for testing or placeholders."),
    )
    background = models.TextField(
        blank=True,
        null=True,
        help_text=_("Optional background description or prompt for image generation."),
    )
    
    def __str__(self):
        return  str(self.image)


class AvatarTraitOption(BaseModel,SoftDeletionModel):
    """Model representing the selection of a trait option or value for an avatar."""

    avatar = models.ForeignKey(
        Avatar,
        on_delete=models.CASCADE,
        help_text=_("The avatar this trait value belongs to."),
    )
    trait_group = models.ForeignKey(
        TraitGroup,
        on_delete=models.CASCADE,
        help_text=_(
            "The trait group this value is for. This links the selection/value back to its category."
        ),
    )
    trait_option = models.ForeignKey(
        TraitOption,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        help_text=_(
            "The selected option, used when the input type is a list of choices."
        ),
    )
    value_text = models.TextField(
        blank=True,
        null=True,
        help_text=_("Stores user-provided text value, for input types like TEXT."),
    )
    value_number = models.FloatField(
        blank=True,
        null=True,
        help_text=_(
            "Stores user-provided numerical value, for input types like SLIDER or SCALE."
        ),
    )
    chosen_at = models.DateTimeField(
        auto_now_add=True, help_text=_("Timestamp of when this was chosen.")
    )

    def __str__(self):
        group_id = self.trait_group.id if self.trait_group else "None"
        group_label = self.trait_group.label if self.trait_group else "No Group"

        option_id = self.trait_option.id if self.trait_option else "None"
        option_value = (
            str(self.trait_option)
            if self.trait_option
            else self.value_text or self.value_number or "No Option"
        )

        return f"Group ID :- {group_id} - {group_label} , Option ID :- {option_id} - {option_value}"
    class Meta:
        verbose_name = "Avatar Categry"
        verbose_name_plural = "Avatar Categories"
        constraints = [
            # Ensures a user cannot select the same option twice for one avatar.
            models.UniqueConstraint(
                fields=["avatar", "trait_option"],
                condition=models.Q(trait_option__isnull=False),
                name="uniq_avatar_trait_option",
            ),
        ]


class GuestAvatarMapping(BaseModel,SoftDeletionModel):
    avatar = models.ForeignKey(
        "Avatar", on_delete=models.CASCADE, related_name="guest_mappings"
    )
    user = models.ForeignKey(
        GuestUser,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="guest_avatar_mappings",
        help_text=_("The user this mapping belongs to, if any."),
    )
    created_at = models.DateTimeField(auto_now_add=True)




class PendingImageJob(BaseModel,SoftDeletionModel):

    job_id = models.CharField(max_length=128, unique=True, db_index=True)
    prompt = models.TextField(null=True, blank=True)
    avatar = models.ForeignKey(Avatar, on_delete=models.CASCADE, related_name="image_jobs")
    avatar_photo = models.ForeignKey(AvatarPhoto, on_delete=models.CASCADE, related_name="image_jobs", null=True, blank=True)
    attachment = models.OneToOneField(
        'chat.Attachment',  
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        related_name="image_job"
    )
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    mode = models.CharField(max_length=64, null=True, blank=True)
    file_path = models.CharField(max_length=512)
    status = models.CharField(max_length=16, choices=ImageGenerationStatus, default=ImageGenerationStatus.PENDING)
    error = models.TextField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return f"{self.job_id} -> {self.status}"


class AvatarLike(BaseModel,SoftDeletionModel):
    """ Model representing a user's liked avatar. 
        This is a many-to-many relationship between a user and an avatar.
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="liked_avatars",
        help_text=_("The user who liked the avatar."),
    )
    avatar = models.ForeignKey(
        Avatar,
        on_delete=models.CASCADE,
        related_name="liked_by_users",
        help_text=_("The avatar that has been liked by the user."),
    )

    class Meta:
        unique_together = ("user", "avatar")
        verbose_name = "Avatar Like"
        verbose_name_plural = "Avatar Likes"
        """ Ensures a user cannot like the same avatar twice.
            This is enforced by the unique_together constraint on (user, avatar).
            Also adds an index on (user, avatar) for efficient lookups.
        """
        constraints = [
            models.UniqueConstraint(fields=["user", "avatar"], name="unique_user_avatar_like")
        ]
        indexes = [
            models.Index(fields=["user", "avatar"])
        ]

    def __str__(self):
        return f"user-{self.user} likes  avatar-{self.avatar}"    
    

class AvatarLikeSummary(AvatarLike):
    """
    Proxy model for displaying avatar like summary in Django Admin.
    """
    class Meta:
        proxy = True
        verbose_name = "Avatar Like Summary"
        verbose_name_plural = "Avatar Like Summaries"
    

class PublicAvatarPhotoGeneration(models.Model):
    """
    Tracks which users have generated photos for public avatars.
    This helps maintain a record of user interactions with public avatar photos.
    """
    avatar_photo = models.ForeignKey(
        'AvatarPhoto',
        on_delete=models.CASCADE,
        related_name='public_generations',
        help_text="The avatar photo that was generated"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='public_avatar_generations',
        help_text="The user who generated this photo",
        null=True,
        blank=True
    )
    guest_user = models.ForeignKey(
        GuestUser,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='public_avatar_generations',
        help_text="The guest user who generated this photo, if any"
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When the generation was initiated"
    )

    class Meta:
        db_table = 'public_avatar_photo_generation'
        verbose_name = 'Public Avatar Photo Generation'
        verbose_name_plural = 'Public Avatar Photo Generations'
        ordering = ['-created_at']
        # Prevent duplicate entries for same user and photo
        unique_together = [['avatar_photo', 'user']]
        indexes = [
            models.Index(fields=['user', 'created_at']),
            models.Index(fields=['avatar_photo', 'created_at']),
        ]

    def __str__(self):
        user_info = f"User {self.user.id}" if self.user else f"Guest {self.guest_user.id}"
        return f"{user_info} - Photo {self.avatar_photo.id} - {self.created_at}"