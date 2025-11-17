# personas/admin.py
import random
import threading
from datetime import timedelta

from django import forms
from django.contrib import admin
from django.contrib.admin import SimpleListFilter
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Count
from django.db.models import Q
from django.db.models.functions import TruncDate
from django.forms import Textarea
from django.forms.models import BaseInlineFormSet
from django.shortcuts import render
from django.urls import path
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from account.models import User
from account.utils import EmailFiler
from account.utils import PersonaTypeFilter
from backend.admin_mixins import AuditTrailAdminMixin
from backend.admin_mixins import IgnoreSoftDeletedFormSet
from backend.admin_mixins import SoftDeletedListFilter
from personas.enum import Visibility
from personas.image_generation import start_image_generation_with_webhook
from personas.models import AvatarLike
from personas.models import AvatarLikeSummary
from personas.serializers import AvatarReadSerializer
from personas.utils import DEFAULT_BACKGROUND_LIST
from personas.utils import generate_ai_prompt_sync

from .enum import ImageGenerationStatus
from .models import Avatar
from .models import AvatarLike
from .models import AvatarLikeSummary
from .models import AvatarPhoto
from .models import AvatarTraitOption
from .models import GuestAvatarMapping
from .models import GuestUser
from .models import PendingImageJob
from .models import PersonaType
from .models import TraitGroup
from .models import TraitOption
from .models import User
from .models import avatar_cover_upload
from .models import avatar_photo_upload
from personas.management.commands.create_avatars import BOYS_POSES , GIRLS_POSES
import random
from personas.models import AvatarPhoto, avatar_cover_upload, avatar_photo_upload
from personas.serializers import AvatarReadSerializer
from personas.image_generation import start_image_generation_with_webhook
from personas.utils import get_gender_from_persona_type
    

# CONSTANTS
# ============================================================================

AUDIT_FIELDS = ("created_by", "updated_by", "created_at", "updated_at","deleted_at", "deleted_by", "deleted_by_email")

# -------- helpers --------

# ============================================================================
# HELPER METHODS
# ============================================================================

def set_audit_fields(obj, user):
    """Set audit fields for created_by and updated_by"""
    now = timezone.now()
    
    if hasattr(obj, "created_by_id") and obj.created_by_id is None:
        obj.created_by = user
        if hasattr(obj, "created_at") and not obj.created_at:
            obj.created_at = now
    
    if hasattr(obj, "updated_by_id"):
        obj.updated_by = user
    if hasattr(obj, "updated_at"):
        obj.updated_at = now



# ============================================================================
# CUSTOM WIDGETS
# ============================================================================

class TraitGroupSelect(forms.Select):
    """Custom widget to add persona_type data attribute to trait group options"""
    
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        if value:
            try:
                trait_group = TraitGroup.objects.get(pk=value)
                option['attrs']['data-persona-type'] = trait_group.persona_type_id
            except TraitGroup.DoesNotExist:
                option['attrs']['data-persona-type'] = ''
        return option


class TraitOptionSelect(forms.Select):
    """Custom widget to add trait_group data attribute to trait option options"""
    
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        if value:
            try:
                trait_option = TraitOption.objects.get(pk=value)
                option['attrs']['data-trait-group'] = trait_option.trait_group_id
            except TraitOption.DoesNotExist:
                option['attrs']['data-trait-group'] = ''
        return option


# ============================================================================
# CUSTOM FORMS
# ============================================================================

class AvatarTraitOptionInlineForm(forms.ModelForm):
    """Custom form for AvatarTraitOption inline with dynamic filtering"""
    
    class Meta:
        model = AvatarTraitOption
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Set up trait_group field with proper initial queryset
        self.fields['trait_group'].queryset = TraitGroup.objects.filter(active=True).order_by(
            'sort_order', 'label'
        )
        self.fields['trait_group'].widget = TraitGroupSelect()

        # FIXED: Always include all trait options, but let JavaScript handle filtering
        # This prevents validation errors when options are dynamically loaded
        self.fields['trait_option'].queryset = TraitOption.objects.filter(active=True).order_by('label')
        self.fields['trait_option'].widget = TraitOptionSelect()

        # Make fields not required initially to prevent premature validation
        self.fields['trait_group'].required = False
        self.fields['trait_option'].required = False

    def clean_trait_group(self):
        """Custom validation for trait_group"""
        trait_group = self.cleaned_data.get('trait_group')
        
        # Skip validation if no value (will be handled by clean())
        if not trait_group:
            return trait_group
            
        return trait_group

    def clean_trait_option(self):
        """Custom validation for trait_option"""
        trait_option = self.cleaned_data.get('trait_option')
        trait_group = self.cleaned_data.get('trait_group')
        
        # Skip validation if no value (will be handled by clean())
        if not trait_option:
            return trait_option
            
        # Validate that trait_option belongs to the selected trait_group
        if trait_group and trait_option.trait_group != trait_group:
            raise ValidationError(
                f'The selected trait option "{trait_option}" does not belong to trait group "{trait_group}".'
            )
            
        return trait_option

    def clean(self):
        """Form-level validation"""
        cleaned_data = super().clean()
        trait_group = cleaned_data.get('trait_group')
        trait_option = cleaned_data.get('trait_option')
        
        # Check if this is a deletion (Django admin sets DELETE flag)
        if self.cleaned_data.get('DELETE'):
            return cleaned_data
            
        # Only require both fields if either is provided (partial completion is OK during editing)
        if trait_group and not trait_option:
            # Allow partial completion during form interaction
            pass
        elif trait_option and not trait_group:
            self.add_error('trait_group', 'Please select a trait group for the selected option.')
        elif trait_group and trait_option:
            # Both provided - validate relationship
            if trait_option.trait_group != trait_group:
                self.add_error('trait_option', 
                    f'The selected option "{trait_option}" is not available for trait group "{trait_group}".')
        
        return cleaned_data


class AvatarAdminForm(forms.ModelForm):
    """Custom form for Avatar admin"""
    
    class Meta:
        model = Avatar
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Any custom initialization for the main Avatar form can go here


# ============================================================================
# CUSTOM FORMSETS
# ============================================================================

class TraitOptionInlineFormSet(IgnoreSoftDeletedFormSet):
    """Inline formset to enforce image/audio rule (optional)"""
    
    def clean(self):
        super().clean()
        media_type = None  # "image" or "audio"
        for form in self.forms:
            if form.cleaned_data.get("DELETE"):
                continue
            img = form.cleaned_data.get("image")
            aud = form.cleaned_data.get("audio")

            if img and aud:
                raise ValidationError("Each option must have either an image OR an audio file, not both.")

            current = "image" if img else "audio" if aud else None
            if current:
                if media_type is None:
                    media_type = current
                elif current != media_type:
                    label = form.cleaned_data.get("label") or "Unnamed option"
                    raise ValidationError(
                        f"All options in this trait group must use the same media type ({media_type}). "
                        f"'{label}' uses {current}."
                    )


class AvatarTraitOptionInlineFormSet(IgnoreSoftDeletedFormSet):
    """Custom FormSet for AvatarTraitOption with validation"""
    
    def clean(self):
        super().clean()
        
        if any(self.errors):
            # Don't run formset validation if individual forms have errors
            return
        
        # Check for duplicate trait groups
        trait_groups = []
        valid_forms = []
        
        for form in self.forms:
            # Skip deleted forms
            if form.cleaned_data.get("DELETE"):
                continue
                
            # Skip empty forms (all fields empty)
            if not any(form.cleaned_data.values()):
                continue
                
            valid_forms.append(form)
            trait_group = form.cleaned_data.get("trait_group")
            
            if trait_group:
                if trait_group in trait_groups:
                    raise ValidationError(
                        f"Duplicate trait group '{trait_group}' is not allowed. "
                        "Each trait group can only be used once per avatar."
                    )
                trait_groups.append(trait_group)

    def add_fields(self, form, index):
        """Add fields and pass request context"""
        super().add_fields(form, index)
        if hasattr(self, 'request'):
            form.request = self.request


# ============================================================================
# BASE MIXINS
# ============================================================================

class HideAuditFieldsMixin:
    """Mixin to hide audit fields and handle audit field setting"""
    
    exclude = AUDIT_FIELDS

    def save_model(self, request, obj, form, change):
        set_audit_fields(obj, request.user)
        super().save_model(request, obj, form, change)

    def save_formset(self, request, form, formset, change):
        # Make sure commit=False happens first so deleted_objects is populated
        instances = formset.save(commit=False)

        # Delete items user marked for deletion
        deleted = getattr(formset, "deleted_objects", [])
        for obj in deleted:
            obj.delete()

        # Save/validate the rest
        for inst in instances:
            set_audit_fields(inst, request.user)
            # If your model.save() calls full_clean(), you can skip this
            inst.full_clean()
            inst.save()

        formset.save_m2m()


# ============================================================================
# CUSTOM LIST FILTERS
# ============================================================================

class UserTypeListFilter(SimpleListFilter):
    """Admin filter for normal user vs guest user avatars."""
    title = 'User Type'
    parameter_name = 'user_type'

    def lookups(self, request, model_admin):
        return (
            ('normal', 'User'),
            ('guest', 'Guest User'),
        )

    def queryset(self, request, queryset):
        if self.value() == 'normal':
            return queryset.filter(user__isnull=False)
        if self.value() == 'guest':
            return queryset.filter(user__isnull=True, guest_mappings__isnull=False).distinct()
        return queryset


# ============================================================================
# INLINE ADMIN CLASSES
# ============================================================================

class TraitGroupInline(admin.TabularInline):
    """Inline admin for TraitGroup inside PersonaType"""

    model = TraitGroup
    extra = 1
    show_change_link = True
    # hide audit + soft delete fields
    exclude = AUDIT_FIELDS
    readonly_fields = ("is_deleted", "created_at", "updated_at", "deleted_at")
    formset = IgnoreSoftDeletedFormSet


    # ✅ only show these fields in inline
    fields = ("key", "label", "input_type", "image", "is_deleted", "created_at", "updated_at", "deleted_at")

    def is_deleted(self, obj):
        return bool(obj.deleted_at)
    is_deleted.boolean = True
    is_deleted.short_description = "Is_Deleted?"


class TraitOptionInline(admin.TabularInline):
    """Inline admin for TraitOption"""
    
    model = TraitOption
    extra = 1
    show_change_link = True
    exclude = AUDIT_FIELDS 
    formset = TraitOptionInlineFormSet
    readonly_fields = ("is_deleted", "created_at", "updated_at", "deleted_at")

    def is_deleted(self, obj):
        return bool(obj.deleted_at)
    is_deleted.boolean = True
    is_deleted.short_description = "Is_Deleted?"


class AvatarTraitOptionInline(AuditTrailAdminMixin, admin.TabularInline):
    """Inline admin for AvatarTraitOption"""
    
    model = AvatarTraitOption
    form = AvatarTraitOptionInlineForm
    formset = AvatarTraitOptionInlineFormSet
    fields = ("trait_group", "trait_option", "is_deleted")
    extra = 1
    exclude = AUDIT_FIELDS 
    readonly_fields = ("is_deleted",)

    class Media:
        js = ('admin/js/avatar_traits.js',)
        
    def get_formset(self, request, obj=None, **kwargs):
        """Override to pass request context and setup proper initialization"""
        FormSet = super().get_formset(request, obj, **kwargs)
        FormSet.request = request
        if obj and hasattr(obj, 'persona_type'):
            FormSet.persona_type_id = obj.persona_type.id if obj.persona_type else None
        else:
            FormSet.persona_type_id = None
        return FormSet
    
    def get_extra(self, request, obj=None, **kwargs):
        """Reduce extra forms for existing objects"""
        if obj and obj.pk:
            return 0
        return 1

    def is_deleted(self, obj):
        return bool(obj.deleted_at)
    is_deleted.boolean = True
    is_deleted.short_description = "Is_Deleted?"

    def has_change_permission(self, request, obj=None):
        if obj and obj.deleted_at:
            return False
        return super().has_change_permission(request, obj)


class AvatarPhotoInline(AuditTrailAdminMixin, admin.TabularInline):
    """Inline admin for AvatarPhoto"""
    
    model = AvatarPhoto
    extra = 1
    exclude = AUDIT_FIELDS + ("is_active",)
    readonly_fields = ("is_deleted", "created_at", "updated_at")
    formfield_overrides = {
        models.TextField: {"widget": Textarea(attrs={"rows": 3, "cols": 30})},
    }
    formset = IgnoreSoftDeletedFormSet
    
    def is_deleted(self, obj):
        return bool(obj.deleted_at)
    is_deleted.boolean = True
    is_deleted.short_description = "Is_Deleted?"

    def has_change_permission(self, request, obj=None):
        if obj and obj.deleted_at:
            return False
        return super().has_change_permission(request, obj)


class AvatarLikeInline(AuditTrailAdminMixin, admin.TabularInline):
    """Inline admin for AvatarLike - allow adding/removing/editing liked avatars"""

    model = AvatarLike
    fk_name = "user"
    extra = 1
    exclude = AUDIT_FIELDS 
    formset = IgnoreSoftDeletedFormSet
    readonly_fields = ("created_at", "updated_at", "deleted_at", "is_deleted")

    def is_deleted(self, obj):
        return bool(obj.deleted_at)
    is_deleted.boolean = True
    is_deleted.short_description = "Is_Deleted?"

    def has_add_permission(self, request, obj=None):
        return True

    def has_delete_permission(self, request, obj=None):
        return True


class PendingImageJobInline(AuditTrailAdminMixin, admin.TabularInline):
    model = PendingImageJob
    extra = 1
    fields = ("job_id", "avatar", "avatar_photo_column", "attachments_column", "prompt", "status", "created_at", "updated_at", "is_deleted")
    readonly_fields = fields
    ordering = ("-created_at",)
    can_delete = True
    formset = IgnoreSoftDeletedFormSet

    
    def avatar_photo_column(self, obj):
        """Show a link to the attachment, with a thumbnail for images."""
        if obj.avatar_photo and obj.avatar_photo.image:
            avatar_photo = obj.avatar_photo
            url = avatar_photo.image.url
            filename = avatar_photo.image.name.split("/")[-1]

            return format_html(
                '<a href="{}" target="_blank">{}</a>',
                url, filename
            )
        else:
            # No attachment, and file upload is not supported here.
            return "No Avatar Photo"
    avatar_photo_column.short_description = "Avatar Photo"

    def is_deleted(self, obj):
        return bool(obj.deleted_at)
    is_deleted.boolean = True
    is_deleted.short_description = "Is_Deleted?"

    def attachments_column(self, obj):
        """Show a link to the attachment, with a thumbnail for images."""
        if obj and obj.pk and obj.attachment:
            attachment = obj.attachment
            url = attachment.file.url
            filename = attachment.file.name.split("/")[-1]
            
            return format_html(
                    
                    '<a href="{}" target="_blank">{}</a>',
                    url, filename
                )
        else:
            # No attachment, and file upload is not supported here.
            return "No attachment"
    attachments_column.short_description = "Attachment"

    def has_change_permission(self, request, obj=None):
        if obj and obj.deleted_at:
            return False
        return super().has_change_permission(request, obj)


# ============================================================================
# MAIN ADMIN CLASSES
# ============================================================================

@admin.register(PersonaType)
class PersonaTypeAdmin(HideAuditFieldsMixin, AuditTrailAdminMixin, admin.ModelAdmin):
    """Admin interface for PersonaType (Person Type)"""
    
    list_display = ("id","label", "code", "active", "created_at")
    search_fields = ("label", "code")
    list_filter = ("active", "created_at", SoftDeletedListFilter)
    ordering = ['-created_at']
    inlines = [TraitGroupInline]
    
    fieldsets = (
        (None, {
            "fields": ("label", "code", "active"),
        }),
        ("Audit Trail", {
            "fields": ("created_at", "created_by", "updated_at", "updated_by"),
        }),
        ("Deletion Info", {
            "fields": ("deleted_at", "deleted_by"),
        }),
    )


@admin.register(TraitGroup)
class TraitGroupAdmin(HideAuditFieldsMixin, AuditTrailAdminMixin, admin.ModelAdmin):
    """Admin interface for TraitGroup (Categories)"""
    
    list_display = ("id","label", "persona_type", "key", "input_type", "active", "sort_order", "created_at")
    search_fields = ("label", "key")
    list_filter = (PersonaTypeFilter, "created_at", SoftDeletedListFilter)                            
    inlines = [TraitOptionInline]
    ordering = ("persona_type", "sort_order", "label")
    
    fieldsets = (
        (None, {
            "fields": ("persona_type", "label", "key", "input_type", "image", "active", "sort_order"),
        }),
        ("Audit Trail", {
            "fields": ("created_at", "created_by", "updated_at", "updated_by"),
        }),
        ("Deletion Info", {
            "fields": ("deleted_at", "deleted_by"),
        }),
    )


@admin.register(Avatar)
class AvatarAdmin(HideAuditFieldsMixin, AuditTrailAdminMixin, admin.ModelAdmin):
    """Admin interface for Avatar"""

    form = AvatarAdminForm
    list_display = (
        "id",
        "__str__",
        "user_link",
        "liked_by_users",
        "persona_type",
        "avatar_images_count",
        "status",
        "visibility",
        "created_at",
    )
    exclude = ("voice_option", "character", "image_generator",)
    search_fields = ("user__email", "name", "country")
    list_filter = (
        EmailFiler,
        PersonaTypeFilter,
        UserTypeListFilter,
        "country",
        "status",
        "visibility",
        "created_at",
        SoftDeletedListFilter
    )
    ordering = ["-created_at"]
    inlines = [AvatarTraitOptionInline, AvatarPhotoInline, PendingImageJobInline]

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = ["user_link", "created_at", "updated_at", "deleted_at", "created_by", "updated_by", "deleted_by"]
        if obj and obj.user and obj.user.deleted_at:
            readonly_fields.append("soft_deleted_user_link")
        return tuple(readonly_fields)
    
    def get_fieldsets(self, request, obj=None):
        main_fields = ["name", "user", "persona_type", "status", "visibility", "cover_image", "is_active"]
        if obj and obj.user and obj.user.deleted_at:
            try:
                user_index = main_fields.index("user")
                main_fields[user_index] = "soft_deleted_user_link"
            
            except ValueError:
                pass
        
        fieldsets = (
            (None, {
                "fields": tuple(main_fields),
            }),
            ("Audit Trail", {
                "fields": ("created_at", "created_by", "updated_at", "updated_by"),
            }),
            ("Deletion Info", {
                "fields": ("deleted_at", "deleted_by"),
            }),
        )
        return fieldsets

    def liked_by_users(self, obj):
        from personas.models import AvatarLike
        count = (
        AvatarLike.objects.filter(avatar=obj, deleted_at__isnull=True)
        .filter(user__deleted_at__isnull=True)
        .count()
        )
        if count > 0:
            url = (
            reverse("admin:account_user_changelist")
            + f"?liked_avatars__avatar__id__exact={obj.id}&deleted_at__isnull=True"
            )
            return format_html('<a href="{}">{}</a>', url, count)
        else:
            return "0"

    liked_by_users.short_description = "Users Liked Avatar"
    
    # find avatar images  
    def avatar_images_count(self, obj):
        count = PendingImageJob.objects.filter(avatar=obj , status = ImageGenerationStatus.COMPLETED , deleted_at__isnull=True).count()
        return count
    avatar_images_count.short_description = "Avatar Images"
    class Media:
        js = ("admin/js/avatar_traits.js",)

    # -----------------------
    # Custom User Displaying
    # -----------------------

    def user_link(self, obj):
        """Show clickable link to active user or guest user mapping"""
        if obj.user:
            url = reverse(
                f"admin:{obj.user._meta.app_label}_{obj.user._meta.model_name}_change",
                args=[obj.user.pk]
            )
            return format_html('<a href="{}">{}</a>', url, obj.user)

        guest_mapping = obj.guest_mappings.first()
        if guest_mapping and guest_mapping.user:
            guest_user = guest_mapping.user
            url = reverse(
                f"admin:{guest_user._meta.app_label}_{guest_user._meta.model_name}_change",
                args=[guest_user.pk]
            )
            return format_html('<a href="{}">{}</a>', url, guest_user)

        return "-"
    user_link.short_description = "User"

    def soft_deleted_user_link(self, obj):
        if obj.user:
            user_url = reverse(f"admin:{User._meta.app_label}_{User._meta.model_name}_change", args=[obj.user.pk])
            return format_html('<a href="{}">{} </a>', user_url, obj.user)
        return "-"
    soft_deleted_user_link.short_description = "User"

    # -----------------------
    # Save Related Hook
    # -----------------------

    def save_related(self, request, form, formsets, change):
        """Override to handle formset saving properly"""
        is_new = not change
        form.save_m2m()

        for formset in formsets:
            if formset.is_valid():
                instances = formset.save(commit=False)
                for instance in instances:
                    set_audit_fields(instance, request.user)
                    instance.save()
                for obj in formset.deleted_objects:
                    obj.delete()
                formset.save_m2m()

        if is_new:
            self._generate_avatar_images_background(request, form.instance)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        
    def _generate_avatar_images_background(self, request, avatar):
        # Serialize avatar info
        data = AvatarReadSerializer(avatar, context={"request": request}).data

        persona_type = data.get("persona_type", {}).get("label", "")
        categories = {
            category["label"]: [option["label"] for option in category.get("options", [])]
            for category in data.get("categories", [])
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
                f"and {get_trait('Photo Style')} style." if get_trait('Photo Style') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front but showing {get_trait('Photo Style')} to make {pronoun_her} look more seductive and luscious."
        else:
            specific_traits = [
                f"with {get_trait('Facial Hair')}," if get_trait('Facial Hair') else "",
                f"and {get_trait('Body Hair')}." if get_trait('Body Hair') else "",
                f"He has {get_trait('Abs Definition')} abs." if get_trait('Abs Definition') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front to make {pronoun_her} look more seductive and luscious."

        # Build the base prompt (same structure as first code)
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

        print(f"Generating images for avatar {avatar.pk} with prompt: {base_prompt}")

        # --- COVER IMAGE ---
        cover_image_path = avatar_cover_upload(avatar, f"cover_{avatar.pk}.png")
        avatar.cover_image.name = cover_image_path
        avatar.save(update_fields=["cover_image"])

        # Copy poses list and shuffle for uniqueness
        if is_female:
            available_poses = GIRLS_POSES.copy()
        else:
            available_poses = BOYS_POSES.copy()
        random.shuffle(available_poses)

        # Select a unique pose for cover image
        cover_pose = available_poses.pop()
        cover_prompt = f"{base_prompt} {pronoun_she} poses {cover_pose}"
        
        print(f"Cover prompt: {cover_prompt}")

        start_image_generation_with_webhook(
            avatar=avatar,
            prompt=cover_prompt,
            target_path=cover_image_path,
            user=None,
            mode="avatar_creation",
        )

        # --- BACKGROUND VARIATIONS ---
        count = 6
        print(f"Generating {count} background variations...")

        for i in range(count):
            variation_path = avatar_photo_upload(
                AvatarPhoto(avatar=avatar), f"variation_{avatar.pk}_{i}.png"
            )
            AvatarPhoto.objects.create(avatar=avatar, image=variation_path)

            # Get a unique pose (fall back to random if list empty)
            if available_poses:
                variation_pose = available_poses.pop()
            else:
                if is_female:
                    variation_pose = random.choice(GIRLS_POSES)
                else:
                    variation_pose = random.choice(BOYS_POSES)

            bg_prompt = f"{base_prompt} {pronoun_she} poses {variation_pose}"
            
            print(f"Variation {i+1} prompt: {bg_prompt}")

            start_image_generation_with_webhook(
                avatar=avatar,
                prompt=bg_prompt,
                target_path=variation_path,
                user=None,
                mode="image_generation",
            )  


@admin.register(AvatarLikeSummary)
class AvatarLikeSummaryAdmin(admin.ModelAdmin):
    """
    Custom Admin Report for Avatar Likes Summary
    (Similar to UserSummaryAdmin)
    """

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return True

    def get_queryset(self, request):
        return AvatarLikeSummary.objects.none()

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('', self.admin_site.admin_view(self.avatar_like_summary_view), name='personas_avatarlikesummary_changelist'),
        ]
        return custom_urls + urls

    def avatar_like_summary_view(self, request):
        """Custom view for avatar like summary"""

        # Get date filters from request
        from_date_input = request.GET.get('from_date', '').strip()
        to_date_input = request.GET.get('to_date', '').strip()

        # Default: last 7 days
        end_date = timezone.now().date()
        start_date = end_date - timedelta(days=6)

        # Parse dates from input
        if to_date_input:
            try:
                end_date = timezone.datetime.strptime(to_date_input, '%Y-%m-%d').date()
            except ValueError:
                pass
        if from_date_input:
            try:
                start_date = timezone.datetime.strptime(from_date_input, '%Y-%m-%d').date()
            except ValueError:
                pass

        if start_date > end_date:
            start_date, end_date = end_date, start_date

        # Generate date list
        date_list = []
        current = start_date
        while current <= end_date:
            date_list.append(current)
            current += timedelta(days=1)

        
        # Query public avatars with their like counts
        avatars_with_likes = (
            Avatar.objects.filter(
                visibility=Visibility.PUBLIC,
                deleted_at__isnull=True
            )
            .annotate(
                like_count=Count(
                    'liked_by_users',
                    filter=Q(liked_by_users__deleted_at__isnull=True)
                )
            )
            .order_by('-like_count', 'name')
        )

        # Prepare headers for the pivot table
        avatar_headers = []
        for avatar in avatars_with_likes:
            avatar_url = reverse('admin:personas_avatar_change', args=[avatar.pk])
            avatar_link = format_html(
                '<a href="{}" style="font-weight:bold; color:#447e9b;">{}</a>',
                avatar_url,
                avatar.name or f"Avatar {avatar.pk}"
            )
            avatar_headers.append({'id': avatar.id, 'link': avatar_link})

        # Aggregate likes per avatar per day
        likes_per_avatar_day = (
            AvatarLike.objects.filter(
                created_at__date__gte=start_date,
                created_at__date__lte=end_date,
                deleted_at__isnull=True,
                avatar__in=avatars_with_likes
            )
            .annotate(day=TruncDate('created_at'))
            .values('day', 'avatar_id')
            .annotate(count=Count('id'))
            .order_by('day')
        )

        # Create a map for quick lookup: {(date, avatar_id): count}
        likes_map_avatar = {(item['day'], item['avatar_id']): item['count'] for item in likes_per_avatar_day}

        # Create a map of user IDs for each day and avatar for clickable links
        likes_user_map = {}
        for like in likes_per_avatar_day:
            day = like['day']
            avatar_id = like['avatar_id']
            user_ids = AvatarLike.objects.filter(
                created_at__date=day,
                avatar_id=avatar_id,
                deleted_at__isnull=True
            ).values_list('user_id', flat=True)
            if day not in likes_user_map:
                likes_user_map[day] = {}
            likes_user_map[day][avatar_id] = list(user_ids)

        # Build summary data for date-wise totals
        summary_data = []
        avatar_totals = {avatar['id']: 0 for avatar in avatar_headers}
        daily_totals_map = {}

        for day in reversed(date_list):
            daily_total = 0
            for avatar_header in avatar_headers:
                avatar_id = avatar_header['id']
                count = likes_map_avatar.get((day, avatar_id), 0)
                daily_total += count
                avatar_totals[avatar_id] += count
            
            daily_totals_map[day] = daily_total
            summary_data.append({
                'date': day,
                'daily_total': daily_total,
            })

        # Build avatar-wise data for template (TRANSPOSED DATA)
        avatar_data_list = []
        total_likes = sum(avatar_totals.values())
        
        for avatar_header in avatar_headers:
            avatar_id = avatar_header['id']
            daily_likes_with_percentage = []
            
            # Collect likes for this avatar across all dates with percentages
            for day in reversed(date_list):
                count = likes_map_avatar.get((day, avatar_id), 0)
                daily_total = daily_totals_map.get(day, 0)
                
                # Calculate percentage of this avatar's likes for this day
                percentage = round((count / daily_total * 100), 1) if daily_total > 0 else 0
                
                if count > 0:
                    user_ids = likes_user_map.get(day, {}).get(avatar_id, [])
                    user_list_url = reverse('admin:account_user_changelist') + f"?id__in={','.join(map(str, user_ids))}"
                    count_display = format_html('<a href="{}">{}</a>', user_list_url, count)
                else:
                    count_display = 0
                
                daily_likes_with_percentage.append({
                    'count': count_display,
                    'percentage': percentage,
                })
            
            # Calculate avatar's percentage of total likes
            avatar_percentage = round((avatar_totals[avatar_id] / total_likes * 100), 1) if total_likes > 0 else 0
            
            avatar_data_list.append({
                'link': avatar_header['link'],
                'daily_likes_with_percentage': daily_likes_with_percentage,
                'total_likes': avatar_totals[avatar_id],
                'percentage': avatar_percentage,
            })

        context = {
            'summary_data': summary_data,
            'avatar_headers': avatar_headers,
            'avatar_data_list': avatar_data_list,
            'start_date': start_date,
            'end_date': end_date,
            'from_date': start_date.strftime('%Y-%m-%d'),
            'to_date': end_date.strftime('%Y-%m-%d'),
            'avatar_totals': list(avatar_totals.values()),
            'total_likes': total_likes,
            'title': 'Public Avatar Like Summary',
            'site_title': self.admin_site.site_title,
            'site_header': self.admin_site.site_header,
            'site_url': self.admin_site.site_url,
            'has_permission': True,
            'opts': AvatarLikeSummary._meta,
            'app_label': 'personas',
        }

        return render(request, 'avatar_like_summary_changelist.html', context)


    
            