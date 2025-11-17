from datetime import timedelta

from django.contrib import admin
from django.contrib.auth.models import Group
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from fcm_django.models import FCMDevice

from backend.admin_mixins import AuditTrailAdminMixin
from backend.admin_mixins import CreatedAtFilter
from backend.admin_mixins import DateJoinedFilter
from backend.admin_mixins import IgnoreSoftDeletedFormSet
from backend.admin_mixins import SoftDeletedListFilter
from personas.admin import AvatarLikeInline

from .models import CustomFCMDevice
from .models import GuestUser
from .models import User
from .models import UserEvent
from .models import UserReportIssue
from .models import UserSetting
from .utils import EmailFiler
from .utils import GuestUserFilter

admin.site.unregister(FCMDevice)

class ActiveSubscriptionFilter(admin.SimpleListFilter):
    title = 'Active Subscription'
    parameter_name = 'active_subscription'

    def lookups(self, request, model_admin):
        return (
            ('yes', 'Active'),
            ('no', 'Inactive'),
        )

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(
                subscription__end_date__gte=timezone.now(),
                subscription__deleted_at__isnull=True
            ).distinct()

        if self.value() == 'no':
            return queryset.exclude(
                subscription__end_date__gte=timezone.now(),
                subscription__deleted_at__isnull=True
            ).distinct()

        return queryset


class RegisteredFilter(admin.SimpleListFilter):
    title = 'Registered'
    parameter_name = 'registered'

    def lookups(self, request, model_admin):
        return (
            ('yes', 'Yes'),
            ('no', 'No'),
        )

    def queryset(self, request, queryset):
        registered_device_ids = CustomFCMDevice.objects.filter(user__isnull=False).values_list('device_id', flat=True)
        if self.value() == 'yes':
            return queryset.filter(device_id__in=registered_device_ids)
        if self.value() == 'no':
            return queryset.exclude(device_id__in=registered_device_ids)
        return queryset
    
# ---------------------------
# Inline for User Settings
# ---------------------------
class UserEventInline(AuditTrailAdminMixin, admin.TabularInline):
    model = UserEvent
    fk_name = "user"
    extra = 0
    fields = ("event_type", "metadata", "created_at", "is_deleted")
    readonly_fields = fields
    ordering = ("-created_at",)
    show_change_link = True
    formset = IgnoreSoftDeletedFormSet

    def is_deleted(self, obj):
        return bool(obj.deleted_at)
    is_deleted.boolean = True
    is_deleted.short_description = "Is Deleted?"

class UserEventGuestUserInline(AuditTrailAdminMixin, admin.TabularInline):
    model = UserEvent
    fk_name = "guest_user"
    extra = 0
    fields = ("event_type", "metadata", "created_at", "is_deleted")
    readonly_fields = fields
    ordering = ("-created_at",)
    formset = IgnoreSoftDeletedFormSet
    show_change_link = True

    def is_deleted(self, obj):
        return bool(obj.deleted_at)
    is_deleted.boolean = True
    is_deleted.short_description = "Is Deleted?"


class UserSettingInline(AuditTrailAdminMixin, admin.StackedInline):
    model = UserSetting
    fk_name = "user"
    fields = ("free_public_avatars", "free_message_count", "free_voice_minutes")
    extra = 0
    formset = IgnoreSoftDeletedFormSet


class UserSettingGuestUserInline(AuditTrailAdminMixin, admin.StackedInline):
    model = UserSetting
    fk_name = "guest_user"
    fields = ("free_public_avatars", "free_message_count")
    extra = 0
    formset = IgnoreSoftDeletedFormSet


# ---------------------------
# GuestUser Admin
# ---------------------------
@admin.register(GuestUser)
class GuestUserAdmin(AuditTrailAdminMixin, admin.ModelAdmin):
    list_display = ("id", "device_id", "platforms", "source", "country", "created_at", "subscription_page_visit")
    search_fields = ("device_id", "country", "source")
    list_filter = ("country","device_type", CreatedAtFilter, RegisteredFilter,SoftDeletedListFilter)
    ordering = ("-created_at",)
    readonly_fields = ("created_at", "last_activity", "deleted_at", "deleted_by")
    list_per_page = 30
    inlines = [UserSettingGuestUserInline, UserEventGuestUserInline]


    fieldsets = (
        (None, {
            'fields': ('device_id', 'device_type', 'source', 'is_active', 'country')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'last_activity'),
        }),
        ('Deletion Info', {
            'fields': ('deleted_at', 'deleted_by'),
        }),
    )

    def platforms(self, obj):
        return obj.device_type or "No devices"
    platforms.short_description = "Platform"

    def subscription_page_visit(self, obj):
        return obj.subscription_page_visits
    subscription_page_visit.short_description = "Subscription Visits"


# ---------------------------
# User Admin (no created_by / updated_by)
# ---------------------------
@admin.register(User)
class UserAdmin(AuditTrailAdminMixin, admin.ModelAdmin):
    list_display = (
        "id", "email", "full_name", "country", "created_at",
        "avatar_count", "message_count", "voice_call_count",
        "subscription_page_visit", 
        "isCurrentlyEnabledSubscription", "source", "platform_counts",
    )
    list_filter = (DateJoinedFilter, "country", ActiveSubscriptionFilter, SoftDeletedListFilter)
    search_fields = ("email", "full_name", "country", "source")
    ordering = ("-date_joined",)
    inlines = [UserSettingInline, AvatarLikeInline, UserEventInline]
    readonly_fields = (
        "id", "date_joined", "remaining_tokens", "device_types",
        "deleted_at", "deleted_by"
    )

    fieldsets = (
        ("Basic Info", {
            "fields": ("id", "email", "full_name", "profile_image", "source", "country", "google_account_id", "apple_account_id","is_interested", "is_ad_free")
        }),
        ("Tokens", {
            "fields": ("tokens", "used_tokens", "remaining_tokens") 
        }),
        ("Permissions", {
            "fields": ("is_active", "is_staff", "remember_me")
        }),
        ("Important Dates", {
            "fields": ("date_joined",)
        }),
        ("Deletion Info", {
            "fields": ("deleted_at", "deleted_by"),
        }),
    )

    def created_at(self, obj):
        return obj.date_joined
    created_at.short_description = "Created At"

    def subscription_page_visit(self, obj):
        return obj.subscription_page_visits
    subscription_page_visit.short_description = "Subscription Visits"

    def device_types(self, obj):
        devices = obj.customfcmdevice_set.all()
        return ", ".join([d.type for d in devices]) if devices.exists() else "No devices"
    device_types.short_description = "Platforms"

    def platform_counts(self, obj):
        devices = obj.customfcmdevice_set.all()
        if not devices.exists():
            return "No devices"

        html_parts = []
        for dtype in ("android", "ios", "web"):
            count = devices.filter(type=dtype).count()
            if count:
                url = reverse("admin:account_customfcmdevice_changelist") + f"?user__id__exact={obj.id}&type={dtype}"
                html_parts.append(format_html('<a href="{}">{} ({})</a>', url, dtype.capitalize(), count))
        return format_html("<br>".join(html_parts))
    platform_counts.short_description = "Platforms"

    def avatar_count(self, obj):
        from personas.models import Avatar
        count = Avatar.objects.all_with_deleted().filter(user=obj).count()
        if count > 0:
            url = reverse(f"admin:{Avatar._meta.app_label}_{Avatar._meta.model_name}_changelist") + f"?user__id__exact={obj.id}"
            return format_html('<a href="{}">{}</a>', url, count)
        else:
            return "0"
    avatar_count.short_description = "Avatars"
        
    def lookup_allowed(self, lookup, value):
        allowed_lookups = [
            "liked_avatars__avatar__id__exact",  # for clickable link
            "deleted_at__isnull",                # for excluding deleted users
        ]
        if lookup in allowed_lookups:
            return True
        return super().lookup_allowed(lookup, value)

    
    def message_count(self, obj):
        from chat.models import Chat
        from chat.models import Message

        # include both active + soft deleted chats
        chats = Chat.objects.all_with_deleted().filter(user=obj)

        # gather all messages (active + soft deleted) for these chats
        messages = Message.objects.all_with_deleted().filter(chat__in=chats)

        # total count
        message_count = messages.count()

        # 🔗 Link (still goes to default admin changelist = non-deleted chats)
        if message_count > 0:
            url = (
                reverse(f"admin:{Chat._meta.app_label}_{Chat._meta.model_name}_changelist")
                + f"?user__id__exact={obj.id}"
            )
        else:
            return "0"

        return format_html('<a href="{}">{}</a>', url, message_count)

    message_count.short_description = "Messages"

    def voice_call_count(self, obj):
        from voice.models import VoiceCall
        count = obj.voicecall_set.count()
        if count > 0:
            url = reverse(f"admin:{VoiceCall._meta.app_label}_{VoiceCall._meta.model_name}_changelist") + f"?user__id__exact={obj.id}"
            return format_html('<a href="{}">{}</a>', url, count)
        else:
            return "0"
    voice_call_count.short_description = "Voice Calls"

    def remaining_tokens(self, obj):
        return (obj.tokens or 0) - (obj.used_tokens or 0)
    remaining_tokens.short_description = "Remaining Tokens"

    def isCurrentlyEnabledSubscription(self, obj):
        return obj.isCurrentlyEnabledSubscription
    isCurrentlyEnabledSubscription.boolean = True
    isCurrentlyEnabledSubscription.short_description = "Active Subscription"


# ---------------------------
# CustomFCMDevice Admin (✅ includes created_by / updated_by)
# ---------------------------
@admin.register(CustomFCMDevice)
class CustomFCMDeviceAdmin(AuditTrailAdminMixin, admin.ModelAdmin):
    list_display = (
        "id", "device_id", "registration_id",
        "user_link", "type", "created_at",
    )
    search_fields = ("device_id", "user__email")
    list_filter = (EmailFiler, "date_created", SoftDeletedListFilter)

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = ["created_at", "updated_at", "deleted_at", "deleted_by", "created_by", "updated_by"]
        if obj and obj.user and obj.user.deleted_at:
            readonly_fields.append("soft_deleted_user_link")
        return readonly_fields

    def get_fieldsets(self, request, obj=None):
        # Base fieldsets
        fieldsets = [
            (None, {"fields": ["device_id", "registration_id", "type", "is_active"]}),
            ("Timestamps", {"fields": ("created_at", "updated_at", "created_by", "updated_by")}),
            ("Deletion Info", {"fields": ("deleted_at", "deleted_by")}),
        ]

        if obj and obj.user and obj.user.deleted_at:
            fieldsets[0][1]["fields"].insert(2, "soft_deleted_user_link")
        else:
            fieldsets[0][1]["fields"].insert(2, "user")
            
        return fieldsets

    def user_link(self, obj):
        if obj.user:
            url = reverse(f"admin:{User._meta.app_label}_{User._meta.model_name}_change", args=[obj.user.pk])
            return format_html('<a href="{}">{}</a>', url, obj.user)
        return "-"
    user_link.short_description = "User"
    
    def soft_deleted_user_link(self, obj):
        if obj.user:
            user_url = reverse(f"admin:{User._meta.app_label}_{User._meta.model_name}_change", args=[obj.user.pk])
            return format_html('<a href="{}">{} </a>', user_url, obj.user)
        return "-"
    soft_deleted_user_link.short_description = "User"

    def created_at(self, obj):
        return obj.date_created
    created_at.admin_order_field = "date_created"
    created_at.short_description = "Created At"


# ---------------------------
# UserReportIssue Admin (✅ includes created_by / updated_by)
# ---------------------------
@admin.register(UserReportIssue)
class UserReportIssueAdmin(AuditTrailAdminMixin, admin.ModelAdmin):
    list_display = ("id", "user_link", "issue", "created_at")
    search_fields = ("user__email", "issue")
    list_filter = (EmailFiler, GuestUserFilter, "created_at", SoftDeletedListFilter)
    ordering = ("-created_at",)
    readonly_fields = ("created_at", "updated_at", "created_by", "updated_by", "deleted_at", "deleted_by")

    fieldsets = (
        (None, {"fields": ("user", "guest_user", "issue")}),
        ("Timestamps", {"fields": ("created_at", "created_by", "updated_at", "updated_by")}),
        ("Deletion Info", {"fields": ("deleted_at", "deleted_by")}),
    )

    def user_link(self, obj):
        if obj.user:
            url = reverse(
                f"admin:{User._meta.app_label}_{User._meta.model_name}_change",
                args=[obj.user.pk],
            )
            return format_html('<a href="{}">{}</a>', url, obj.user)

        if obj.guest_user:
            url = reverse(
                f"admin:{obj.guest_user._meta.app_label}_{obj.guest_user._meta.model_name}_change",
                args=[obj.guest_user.pk],
            )
            return format_html('<a href="{}">{}</a>', url, obj.guest_user)

        return "-"

    user_link.short_description = "User"


# Unregister Group if registered
try:
    admin.site.unregister(Group)
except admin.sites.NotRegistered:
    pass



from datetime import timedelta, datetime
from django.db.models.functions import TruncDate
from django.db.models import Count
from django.utils import timezone
from django.shortcuts import render
from django.urls import path, reverse
from django.utils.html import format_html
from django.contrib import admin
from account.models import UserSummary, User, GuestUser, CustomFCMDevice

@admin.register(UserSummary)
class UserSummaryAdmin(admin.ModelAdmin):
    """
    Custom Admin for User Summary Report
    This uses a completely custom view to avoid Django admin's filter interference
    """
    
    def has_add_permission(self, request):
        return False
    
    def has_delete_permission(self, request, obj=None):
        return False
    
    def has_change_permission(self, request, obj=None):
        return True
    
    def get_queryset(self, request):
        return UserSummary.objects.none()
    
    def get_urls(self):
        """Override to add custom URL"""
        urls = super().get_urls()
        custom_urls = [
            path('', self.admin_site.admin_view(self.user_summary_view), name='account_usersummary_changelist'),
        ]
        return custom_urls + urls
    
    def user_summary_view(self, request):
        """
        Fully custom view for user summary report
        """
        # Parse date inputs from GET params
        from_date_input = request.GET.get('from_date', '').strip()
        to_date_input = request.GET.get('to_date', '').strip()
        
        # Default range: last 7 days (using localtime to ensure correct timezone)
        end_date = timezone.localtime(timezone.now()).date()
        start_date = end_date - timedelta(days=6)
        
        if to_date_input:
            try:
                end_date = datetime.strptime(to_date_input, '%Y-%m-%d').date()
            except ValueError:
                pass
        
        if from_date_input:
            try:
                start_date = datetime.strptime(from_date_input, '%Y-%m-%d').date()
            except ValueError:
                pass
        
        if start_date > end_date:
            start_date, end_date = end_date, start_date
        
        # Convert dates to timezone-aware datetimes for filtering
        start_datetime = timezone.make_aware(datetime.combine(start_date, datetime.min.time()))
        end_datetime = timezone.make_aware(datetime.combine(end_date, datetime.max.time()))
        
        # Generate date list
        date_list = []
        current = start_date
        while current <= end_date:
            date_list.append(current)
            current += timedelta(days=1)
        
        # Aggregate registered users
        registered = (
            User.objects.filter(
                date_joined__gte=start_datetime,
                date_joined__lte=end_datetime,
                is_active=True,
                deleted_at__isnull=True
            )
            .annotate(day=TruncDate('date_joined'))
            .values('day')
            .annotate(count=Count('id'))
        )
        
        # Get device IDs of guests who have registered as users to exclude them from guest counts
        registered_device_ids = list(CustomFCMDevice.objects.filter(
            user__isnull=False
        ).exclude(device_id__isnull=True).exclude(device_id='').values_list('device_id', flat=True).distinct())

        # Aggregate guest users with TruncDate for consistency
        guest = (
            GuestUser.objects.filter(
                created_at__gte=start_datetime,
                created_at__lte=end_datetime,
                is_active=True,
                deleted_at__isnull=True,
            )
            .exclude(device_id__in=registered_device_ids if registered_device_ids else [])
            .annotate(day=TruncDate('created_at'))
            .values('day')
            .annotate(count=Count('id', distinct=True))
        )
        
        # For each day, count users who registered on that day and have ever used features
        from personas.models import Avatar, GuestAvatarMapping
        from chat.models import Chat, Message
        from voice.models import VoiceCall
        
        # Initialize dictionaries
        avatar_dict = {}
        avatar_guest_dict = {}
        message_dict = {}
        voice_dict = {}
        
        # Process each day
        for day in date_list:
            # Create timezone-aware datetime range for this specific day
            day_start = timezone.make_aware(datetime.combine(day, datetime.min.time()))
            day_end = timezone.make_aware(datetime.combine(day, datetime.max.time()))
            
            # Users who registered on this specific day
            users_registered_today = User.objects.filter(
                date_joined__gte=day_start,
                date_joined__lte=day_end,
                is_active=True,
                deleted_at__isnull=True
            )
            
            guest_users_created_today = GuestUser.objects.filter(
                created_at__gte=day_start,
                created_at__lte=day_end,
                is_active=True,
                deleted_at__isnull=True
            ).exclude(device_id__in=registered_device_ids if registered_device_ids else [])
            
            # Count users who registered today and have ever created avatars
            users_with_avatars = users_registered_today.filter(
                id__in=Avatar.objects.filter(
                    user__isnull=False,
                    deleted_at__isnull=True
                ).values_list('user_id', flat=True)
            ).count()
            
            # Count guest users created today and have ever created avatars
            guest_users_with_avatars = guest_users_created_today.filter(
                id__in=GuestAvatarMapping.objects.filter(
                    user__isnull=False
                ).values_list('user_id', flat=True)
            ).count()
            
            # Count users who registered today and have ever sent messages
            users_with_messages = users_registered_today.filter(
                id__in=Chat.objects.filter(
                    user__isnull=False,
                    messages__isnull=False
                ).values_list('user_id', flat=True)
            ).count()
            
            # Count users who registered today and have ever made voice calls
            users_with_voice = users_registered_today.filter(
                id__in=VoiceCall.objects.filter(
                    user__isnull=False
                ).values_list('user_id', flat=True)
            ).count()
            
            # Store the counts
            avatar_dict[day] = users_with_avatars
            avatar_guest_dict[day] = guest_users_with_avatars
            message_dict[day] = users_with_messages
            voice_dict[day] = users_with_voice
        
        
        reg_dict = {item['day']: item['count'] for item in registered}
        guest_dict = {item['day']: item['count'] for item in guest}
        
        
        # Build summary table with clickable links
        summary_data = []
        total_registered = 0
        total_guest = 0
        total_avatar = 0
        total_guest_avatar = 0
        total_message = 0
        total_voice = 0
        
        for day in reversed(date_list):
            reg_count = reg_dict.get(day, 0)
            guest_count = guest_dict.get(day, 0)
            avatar_count = avatar_dict.get(day, 0)
            message_count = message_dict.get(day, 0)
            avatar_guest_count = avatar_guest_dict.get(day, 0)
            voice_count = voice_dict.get(day, 0)
            
            # Create timezone-aware datetime range for this day
            day_start = timezone.make_aware(datetime.combine(day, datetime.min.time()))
            day_end = timezone.make_aware(datetime.combine(day, datetime.max.time()))
            
            # URL for registered users
            if reg_count:
                reg_url = reverse('admin:account_user_changelist') + f'?date_joined__date={day}&is_active__exact=True&deleted_at__isnull=1'
                reg_link = format_html(
                    '<a href="{}" style="font-weight:bold; color:#447e9b;">{}</a>',
                    reg_url,
                    reg_count
                )
            else:
                reg_link = format_html('<span style="color:#999;">0</span>')
            
            # URL for guest users
            if guest_count:
                # Get the actual guest user IDs for this day (excluding registered ones)
                guest_user_ids = GuestUser.objects.filter(
                    created_at__gte=day_start,
                    created_at__lte=day_end,
                    is_active=True,
                    deleted_at__isnull=True
                ).exclude(
                    device_id__in=registered_device_ids if registered_device_ids else []
                ).values_list('id', flat=True)
                
                if guest_user_ids:
                    guest_url = (
                        reverse('admin:account_guestuser_changelist') 
                        + f"?id__in={','.join(map(str, guest_user_ids))}"
                    )
                    guest_link = format_html(
                        '<a href="{}" style="font-weight:bold; color:#447e9b;">{}</a>',
                        guest_url,
                        guest_count
                    )
                else:
                    guest_link = format_html('<span style="color:#999;">0</span>')
            else:
                guest_link = format_html('<span style="color:#999;">0</span>')
            
            
            # Avatar Created User count
            if avatar_count:
                # Create timezone-aware datetime range for this day
                day_start = timezone.make_aware(datetime.combine(day, datetime.min.time()))
                day_end = timezone.make_aware(datetime.combine(day, datetime.max.time()))
                
                # Get users who registered on `day` and have ever created an avatar.
                user_ids = User.objects.filter(
                    date_joined__gte=day_start,
                    date_joined__lte=day_end,
                    is_active=True,
                    deleted_at__isnull=True,
                    id__in=Avatar.objects.filter(user__isnull=False, deleted_at__isnull=True).values_list('user_id', flat=True)
                ).values_list('id', flat=True).distinct()
                avatar_url = (
                    reverse('admin:account_user_changelist')
                    + f"?id__in={','.join(map(str, user_ids))}"
                )
                avatar_link = format_html(
                    '<a href="{}" style="font-weight:bold; color:#447e9b;">{}</a>',
                    avatar_url,
                    avatar_count,
                )
            else:
                avatar_link = format_html('<span style="color:#999;">0</span>')
                
                
            # Avatar Created Guest User count
            if avatar_guest_count:
                # Create timezone-aware datetime range for this day
                day_start = timezone.make_aware(datetime.combine(day, datetime.min.time()))
                day_end = timezone.make_aware(datetime.combine(day, datetime.max.time()))
                
                # Get guest users created on `day` and have ever created an avatar.
                guest_user_ids = GuestUser.objects.filter(
                    created_at__gte=day_start,
                    created_at__lte=day_end,
                    is_active=True,
                    deleted_at__isnull=True,
                    id__in=GuestAvatarMapping.objects.filter(user__isnull=False).values_list('user_id', flat=True)
                ).values_list('id', flat=True).distinct()

                avatar_guest_url = (
                    reverse('admin:account_guestuser_changelist')
                    + f"?id__in={','.join(map(str, guest_user_ids))}"
                )
                avatar_guest_link = format_html(
                    '<a href="{}" style="font-weight:bold; color:#447e9b;">{}</a>',
                    avatar_guest_url,
                    avatar_guest_count
                )
            else:
                avatar_guest_link = format_html('<span style="color:#999;">0</span>')
                
            # User sent message count
            
            if message_count:
                # Create timezone-aware datetime range for this day
                day_start = timezone.make_aware(datetime.combine(day, datetime.min.time()))
                day_end = timezone.make_aware(datetime.combine(day, datetime.max.time()))
                
                # Get users who registered on `day` and have ever sent a message.
                user_ids = User.objects.filter(
                    date_joined__gte=day_start,
                    date_joined__lte=day_end,
                    is_active=True,
                    deleted_at__isnull=True,
                    id__in=Chat.objects.filter(user__isnull=False, messages__isnull=False).values_list('user_id', flat=True)
                ).values_list('id', flat=True).distinct()

                message_url = (
                    reverse('admin:account_user_changelist')
                    + f"?id__in={','.join(map(str, user_ids))}"
                )
                message_link = format_html(
                    '<a href="{}" style="font-weight:bold; color:#447e9b;">{}</a>',
                    message_url,
                    message_count
                )
            else:
                message_link = format_html('<span style="color:#999;">0</span>')

                
            # User voice call count
            if voice_count:
                # Create timezone-aware datetime range for this day
                day_start = timezone.make_aware(datetime.combine(day, datetime.min.time()))
                day_end = timezone.make_aware(datetime.combine(day, datetime.max.time()))
                
                # Get users who registered on `day` and have ever made a voice call.
                user_ids = User.objects.filter(
                    date_joined__gte=day_start,
                    date_joined__lte=day_end,
                    is_active=True,
                    deleted_at__isnull=True,
                    id__in=VoiceCall.objects.filter(user__isnull=False).values_list('user_id', flat=True)
                ).values_list('id', flat=True).distinct()

                voice_url = (
                    reverse('admin:account_user_changelist') + f"?id__in={','.join(map(str, user_ids))}"
                )
                voice_link = format_html(
                    '<a href="{}" style="font-weight:bold; color:#447e9b;">{}</a>',
                    voice_url,
                    voice_count
                )
            else:
                voice_link = format_html('<span style="color:#999;">0</span>')
                
                
            
            # Calculate percentages
            guest_avatar_percentage = (avatar_guest_count / guest_count * 100) if guest_count > 0 else 0
            user_avatar_percentage = (avatar_count / reg_count * 100) if reg_count > 0 else 0  # % of registered users who created avatars
            message_percentage = (message_count / reg_count * 100) if reg_count > 0 else 0  # % of registered users who used chat feature
            voice_percentage = (voice_count / reg_count * 100) if reg_count > 0 else 0  # % of registered users who used voice call feature
            
            # Calculate user type percentages (guest vs registered among total users)
            total_users = reg_count + guest_count
            guest_percentage = (guest_count / total_users * 100) if total_users > 0 else 0
            registered_percentage = (reg_count / total_users * 100) if total_users > 0 else 0
            
            summary_data.append({
                'date': day,
                'registered_count': reg_link,
                'guest_count': guest_link,
                'avatar_count': avatar_link,
                'avatar_guest_count': avatar_guest_link,
                'voice_count': voice_link,
                'message_count': message_link,
                'total_count': reg_count + guest_count,
                # Raw counts for percentage calculations
                'reg_count': reg_count,
                'guest_count_raw': guest_count,
                'avatar_count_raw': avatar_count,
                'avatar_guest_count_raw': avatar_guest_count,
                'message_count_raw': message_count,
                'voice_count_raw': voice_count,
                # Percentages
                'guest_avatar_percentage': round(guest_avatar_percentage, 1),
                'user_avatar_percentage': round(user_avatar_percentage, 1),
                'message_percentage': round(message_percentage, 1),
                'voice_percentage': round(voice_percentage, 1),
                # User type percentages
                'guest_percentage': round(guest_percentage, 1),
                'registered_percentage': round(registered_percentage, 1),
            })
            
            total_registered += reg_count
            total_guest += guest_count
            total_avatar += avatar_count
            total_guest_avatar += avatar_guest_count
            total_message += message_count
            total_voice += voice_count
        
        # Calculate total percentages
        total_guest_avatar_percentage = (total_guest_avatar / total_guest * 100) if total_guest > 0 else 0
        total_user_avatar_percentage = (total_avatar / total_registered * 100) if total_registered > 0 else 0  # % of registered users who created avatars
        total_message_percentage = (total_message / total_registered * 100) if total_registered > 0 else 0  # % of registered users who used chat feature
        total_voice_percentage = (total_voice / total_registered * 100) if total_registered > 0 else 0  # % of registered users who used voice call feature
        
        # Calculate total user type percentages
        total_all_users = total_registered + total_guest
        total_guest_percentage = (total_guest / total_all_users * 100) if total_all_users > 0 else 0
        total_registered_percentage = (total_registered / total_all_users * 100) if total_all_users > 0 else 0
        
        # Context for template
        context = {
            'summary_data': summary_data,
            'start_date': start_date,
            'end_date': end_date,
            'from_date': start_date.strftime('%Y-%m-%d'),
            'to_date': end_date.strftime('%Y-%m-%d'),
            'total_registered': total_registered,
            'total_guest': total_guest,
            'total_avatar': total_avatar,
            'total_guest_avatar': total_guest_avatar,
            'total_message': total_message,
            'total_voice': total_voice,
            'total_all': total_registered + total_guest,
            # Total percentages
            'total_guest_avatar_percentage': round(total_guest_avatar_percentage, 1),
            'total_user_avatar_percentage': round(total_user_avatar_percentage, 1),
            'total_message_percentage': round(total_message_percentage, 1),
            'total_voice_percentage': round(total_voice_percentage, 1),
            # Total user type percentages
            'total_guest_percentage': round(total_guest_percentage, 1),
            'total_registered_percentage': round(total_registered_percentage, 1),
            'title': 'User Summary Report',
            'site_title': self.admin_site.site_title,
            'site_header': self.admin_site.site_header,
            'site_url': self.admin_site.site_url,
            'has_permission': True,
            'opts': UserSummary._meta,
            'app_label': 'account',
        }
        
        return render(request, 'admin/account/user_summary_changelist.html', context)
    
