from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from account.utils import EmailFiler
from backend.admin_mixins import AuditTrailAdminMixin
from backend.admin_mixins import SoftDeletedListFilter
from transaction.enum import ONE_TIME_PRODUCT_MAP

from .models import OneTimeProduct
from .models import Subscription
from .models import User


class BaseTransactionAdmin(AuditTrailAdminMixin, admin.ModelAdmin):
    """Common reusable admin logic for Subscription & OneTimeProduct with audit trail."""

    # Reusable methods for displaying user info
    def user_email(self, obj):
        return obj.user.email if obj.user else None
    user_email.short_description = "Email"

    def user_full_name(self, obj):
        return obj.user.full_name if obj.user else None
    user_full_name.short_description = "Full Name"

    def user_link(self, obj):
        if obj.user:
            url = reverse(
                f"admin:{User._meta.app_label}_{User._meta.model_name}_change",
                args=[obj.user.pk],
            )
            return format_html('<a href="{}">{}</a>', url, obj.user)
        return "-"
    user_link.short_description = "User"


@admin.register(Subscription)
class SubscriptionAdmin(BaseTransactionAdmin):
    list_display = [
        'id',
        'user_link',
        'user_full_name',
        'transaction_id',
        'original_transaction_id',
        'platform',
        'status',
        'created_at',
    ]

    list_filter = [
        EmailFiler,
        "platform",
        "status",
        "plan",
        "created_at",
        SoftDeletedListFilter,
    ]
    search_fields = [
        "transaction_id",
        "original_transaction_id",
        "id",
        "product_id",
        "user__email",
        "user__full_name",
    ]
    ordering = ["-created_at"]

    fieldsets = (
        ("User Info", {
            "fields": ("user", "user_email", "user_full_name"),
        }),
        ("Subscription Info", {
            "fields": ('transaction_id', 'product_id', 'plan', 'platform', 'status', 'quantity', 'purchase_token', 'receipt','original_transaction_id')
        }),
        ("Timestamps", {
            "fields": (
                "created_at", "created_by",
                "updated_at", "updated_by",
                "start_date", "end_date"
            ),
        }),
        ("Google Play Specific", {
            "fields": (
                "notification_type",
                "subscription_payload",
                "order_id",
                "package_name",
                "purchase_state",
                "auto_renewing",
                "acknowledged",
            ),
        }),
        ("Deletion Info", {
            "fields": ("deleted_at", "deleted_by"),
        }),
    )

    readonly_fields = [
        "id",
        "user_email",
        "user_full_name",
        "created_at",
        "created_by",
        "updated_at",
        "updated_by",
        "deleted_at",
        "deleted_by",
    ]


@admin.register(OneTimeProduct)
class OneTimeProductAdmin(BaseTransactionAdmin):
    list_display = [
        "id",
        "user_link",
        "user_full_name",
        "transaction_id",
        "platform",
        "created_at",
    ]

    list_filter = [
        EmailFiler,
        "platform",
        "created_at",
        SoftDeletedListFilter,
    ]
    search_fields = [
        "transaction_id",
        "id",
        "product_id",
        "user__email",
        "user__full_name",
    ]
    ordering = ["-created_at"]

    fieldsets = (
        ("User Info", {
            "fields": ("user", "user_email", "user_full_name"),
        }),
        ("Product Info", {
            "fields": (
                "transaction_id",
                "product_id",
                "platform",
                "purchase_state",
                "quantity",
                "purchase_token",
                "receipt",
            ),
        }),
        ("Timestamps", {
            "fields": (
                "created_at", "created_by",
                "updated_at", "updated_by",
            ),
        }),
        ("Google Play Specific", {
            "fields": ("product_payload", "order_id", "acknowledged"),
        }),
        ("Deletion Info", {
            "fields": ("deleted_at", "deleted_by"),
        }),
    )

    readonly_fields = [
        "id",
        "user_email",
        "user_full_name",
        "created_at",
        "created_by",
        "updated_at",
        "updated_by",
        "deleted_at",
        "deleted_by",
    ]
