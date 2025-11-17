from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from account.models import User
from account.utils import EmailFiler
from backend.admin_mixins import AuditTrailAdminMixin
from backend.admin_mixins import SoftDeletedListFilter
from personas.models import Avatar

from .models import VoiceCall


@admin.register(VoiceCall)
class VoiceCallAdmin(AuditTrailAdminMixin, admin.ModelAdmin):
    list_display = [
        "id",
        "user_link",
        "avatar_link",
        "started_at",
        "ended_at",
        "duration_display",
        "tokens_billed",
        "end_reason",
    ]
    list_display_links = ["id", "user_link"]
    search_fields = ["bridge_id", "user__email", "avatar__name", "end_reason"]
    list_filter = [
        EmailFiler,
        "end_reason",
        "started_at",
        SoftDeletedListFilter,
    ]
    ordering = ["-started_at"]

    readonly_fields = [
        "id",
        "bridge_id",
        "started_at",
        "ended_at",
        "duration_sec",
        "tokens_billed",
        "recording_user_link",
        "recording_ai_link",
        "recording_merged_link",
        "created_at",
        "created_by",
        "updated_at",
        "updated_by",
        "deleted_at",
        "deleted_by",
    ]

    fieldsets = (
        ("Call Info", {
            "fields": (
                "id",
                "bridge_id",
                "user",
                "avatar",
                "voice",
                "end_reason",
            )
        }),
        ("Transccription And Billing", {
            "fields":(
                "transcript_text",
                "transcript_json",
                "openai_usage",
                "openai_cost"
            )
        }),
        ("Recordings", {
            "fields": (
                "recording_merged_link",
            )
        }),
        ("Billing", {
            "fields": ("tokens_billed", "duration_sec"),
        }),
        ("Timestamps", {
            "fields": (
                "started_at",
                "ended_at",
                "created_at",
                "created_by",
                "updated_at",
                "updated_by",
            )
        }),
        ("Deletion Info", {
            "fields": ("deleted_at", "deleted_by"),
        }),
    )

    # ---------- Custom Columns ----------
    def user_link(self, obj):
        if obj.user:
            url = reverse(
                f"admin:{User._meta.app_label}_{User._meta.model_name}_change",
                args=[obj.user.pk],
            )
            return format_html('<a href="{}">{}</a>', url, obj.user)
        return "-"
    user_link.short_description = "User"

    def avatar_link(self, obj):
        if obj.avatar:
            url = reverse(
                f"admin:{Avatar._meta.app_label}_{Avatar._meta.model_name}_change",
                args=[obj.avatar.pk],
            )
            return format_html('<a href="{}">{}</a>', url, obj.avatar)
        return "-"
    avatar_link.short_description = "Avatar"

    def duration_display(self, obj):
        """Show human-friendly duration"""
        if not obj.duration_sec:
            return "—"
        minutes, seconds = divmod(obj.duration_sec, 60)
        return f"{minutes}m {seconds}s" if minutes else f"{seconds}s"
    duration_display.short_description = "Duration"

    # ---------- Recording Links ----------
    def recording_user_link(self, obj):
        if obj.recording_user_path:
            return format_html(
                '<a href="{}" target="_blank">User Recording</a>',
                obj.recording_user_path,
            )
        return "—"
    recording_user_link.short_description = "Recording (User)"

    def recording_ai_link(self, obj):
        if obj.recording_ai_path:
            return format_html(
                '<a href="{}" target="_blank">AI Recording</a>',
                obj.recording_ai_path,
            )
        return "—"
    recording_ai_link.short_description = "Recording (AI)"

    def recording_merged_link(self, obj):
        if obj.recording_merged_path:
            return format_html(
                '<a href="{}" target="_blank">Merged Recording</a>',
                obj.recording_merged_path,
            )
        return "—"
    recording_merged_link.short_description = "Recording (Merged)"
