from django import forms
from django.contrib import admin
from django.db import models
from django.forms import Textarea
from django.forms.widgets import ClearableFileInput
from django.urls import reverse
from django.utils.html import format_html

from account.models import User
from account.utils import AvatarFilter
from account.utils import EmailFiler
from backend.admin_mixins import AuditTrailAdminMixin
from backend.admin_mixins import SoftDeletedListFilter

from .enum import AttachmentType
from .models import Attachment
from .models import Chat
from .models import Message
from .models import Theme


class MessageAttachmentInlineForm(forms.ModelForm):
    file = forms.FileField(
        required=False,
        label="Attachment",
        widget=ClearableFileInput
    )
    attachment_type = forms.ChoiceField(
        choices=AttachmentType.choices,
        required=False,
        label="Attachment Type"
    )

    class Meta:
        model = Message
        fields = ("message_type", "human_message", "avatar_message", "message_cost")

    def save(self, commit=True):
        message = super().save(commit)
        file = self.cleaned_data.get("file")
        attachment_type = self.cleaned_data.get("attachment_type")

        if file:
            Attachment.objects.create(
                chat=message.chat,
                message=message,
                file=file,
                attachment_type=attachment_type or AttachmentType.FILE,
            )
        return message


class InlineMessage(AuditTrailAdminMixin, admin.TabularInline):
    model = Message
    extra = 0
    fields = (
        "message_type",
        "human_message",
        "avatar_message",
        "message_cost",
        "attachments_column",
        "attachment_type_column",
        "is_deleted",
    )
    readonly_fields = (
        "message_type",
        "human_message",
        "avatar_message",
        "message_cost",
        "attachments_column",
        "attachment_type_column",
        "is_deleted",
        "created_at", "created_by",
        "updated_at", "updated_by",
        "deleted_at", "deleted_by",
    )
    ordering = ["-created_at"]
    can_delete = False
    show_change_link = False

    formfield_overrides = {
        models.TextField: {"widget": Textarea(attrs={"rows": 3, "cols": 30})},
        models.JSONField: {"widget": Textarea(attrs={"rows": 3, "cols": 30})},
    }

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.order_by("-created_at")

    def has_add_permission(self, request, obj=None):
        """❌ Prevent adding new messages in admin"""
        return False

    def has_change_permission(self, request, obj=None):
        """✅ Allow view but disable editing"""
        return False

    def attachments_column(self, obj):
        """Show first attachment link if exists"""
        if obj and obj.pk and obj.attachments.exists():
            attachment = obj.attachments.first()
            return format_html(
                '<a href="{}" target="_blank">{}</a>',
                attachment.file.url,
                attachment.file.name.split("/")[-1],
            )
        return "—"
    attachments_column.short_description = "Attachments"

    def attachment_type_column(self, obj):
        """Show attachment type if exists"""
        if obj and obj.pk and obj.attachments.exists():
            return obj.attachments.first().get_attachment_type_display()
        return "—"
    attachment_type_column.short_description = "Attachment Type"

    def is_deleted(self, obj):
        return bool(obj.deleted_at)
    is_deleted.boolean = True
    is_deleted.short_description = "Is Deleted?"


@admin.register(Chat)
class ChatAdmin(AuditTrailAdminMixin, admin.ModelAdmin):
    inlines = [InlineMessage]
    list_display = ("chat_id", "user_link", "avatar_link", "message_count", "created_at", "country")
    list_display_links = ["chat_id"]
    search_fields = ("chat_id", "avatar__name", "user__email", "country")
    ordering = ["-created_at"]
    list_filter = (EmailFiler, AvatarFilter, "created_at", SoftDeletedListFilter)
    
    def get_readonly_fields(self, request, obj=None):
        readonly_fields = [
            "chat_id",
            "created_at", "created_by",
            "updated_at", "updated_by",
            "deleted_at", "deleted_by",
        ]
        if obj and obj.user and obj.user.deleted_at:
            readonly_fields.append("soft_deleted_user_link")
            readonly_fields.append("soft_delete_user_avatar_link")
        return tuple(readonly_fields)

    def get_fieldsets(self, request, obj=None):
        main_fields = ["chat_id", "user", "avatar", "country", "last_message"]
        if obj and obj.user and obj.user.deleted_at:
            try:
                user_index = main_fields.index("user")
                avatar_index = main_fields.index("avatar")
                main_fields[user_index] = "soft_deleted_user_link"
                main_fields[avatar_index] = "soft_delete_user_avatar_link"
                
            except ValueError:
                pass

        fieldsets = (
            (None, {
                "fields": tuple(main_fields),
            }),
            ("Timestamps", {
                "fields": ("created_at", "created_by", "updated_at", "updated_by"),
            }),
            ("Deletion Info", {
                "fields": ("deleted_at", "deleted_by"),
            }),
        )
        return fieldsets

    def user_link(self, obj):
        if obj.user:
            url = reverse(
                f"admin:{User._meta.app_label}_{User._meta.model_name}_change",
                args=[obj.user.pk],
            )
            return format_html('<a href="{}">{}</a>', url, obj.user)

        guest_mapping = obj.avatar.guest_mappings.first()
        if guest_mapping and guest_mapping.user:
            guest_user = guest_mapping.user
            url = reverse(
                f"admin:{guest_user._meta.app_label}_{guest_user._meta.model_name}_change",
                args=[guest_user.pk],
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
    
    def soft_delete_user_avatar_link(self,obj):
        if obj.avatar:
            avatar_url = reverse(f"admin:{obj.avatar._meta.app_label}_{obj.avatar._meta.model_name}_change", args=[obj.avatar.pk])
            return format_html('<a href="{}">{} </a>', avatar_url, obj.avatar)
        return "-"
    soft_delete_user_avatar_link.short_description = "Avatar"
    
    def avatar_link(self, obj):
        if obj.avatar:
            url = reverse(f"admin:{obj.avatar._meta.app_label}_{obj.avatar._meta.model_name}_change", args=[obj.avatar.pk])
            return format_html('<a href="{}">{}</a>', url, obj.avatar)
        return "-"
    avatar_link.short_description = "Avatar"
    
    def message_count(self, obj):
        """Show number of messages for this chat"""
        return Message.objects.all_with_deleted().filter(chat=obj).count()
    message_count.short_description = "Messages"


@admin.register(Theme)
class ThemeAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active", "created_at", "updated_at")
    list_filter = ("is_active","created_at")
    search_fields = ("name", "description")
    ordering = ("name",)
    