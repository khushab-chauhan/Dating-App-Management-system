from django.contrib import admin
from django.db.models import Model
from django.forms.models import BaseInlineFormSet
from django.utils import timezone
from datetime import timedelta,date 
from django.contrib.admin import SimpleListFilter
from django.utils.translation import gettext_lazy as _


class IgnoreSoftDeletedFormSet(BaseInlineFormSet):
    def clean(self):
        # Run default validation first
        super().clean()

        # Ignore errors for soft-deleted rows
        for form in self.forms:
            if form.instance and getattr(form.instance, "deleted_at", None):
                form._errors.clear()

class AuditTrailAdminMixin:
    """
    Admin mixin to:
    ✅ Track created_at, created_by
    ✅ Track updated_at, updated_by
    ✅ Handle soft delete (deleted_at, deleted_by)
    ✅ Show deleted_by_email in readonly fields without DB column
    """
    readonly_fields = (
        "created_at", "created_by",
        "updated_at", "updated_by",
        "deleted_at", "deleted_by", "deleted_by_email"
    )

    # Property to show email of user who deleted the object
    def deleted_by_email(self, obj):
        if obj.deleted_by:
            return getattr(obj.deleted_by, "email", None)
        return None
    deleted_by_email.short_description = "Deleted By Email"

    # ----------- QUERYSET -----------
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if hasattr(self.model, "objects") and hasattr(self.model.objects, "all_with_deleted"):
            return self.model.objects.all_with_deleted()
        return qs

    # ----------- CREATE / UPDATE -----------
    def save_model(self, request, obj, form, change):
        now = timezone.now()

        # Created
        if not change:
            if hasattr(obj, "created_at") and not obj.created_at:
                obj.created_at = now
            if hasattr(obj, "created_by") and not obj.created_by:
                obj.created_by = request.user

        # Updated
        if hasattr(obj, "updated_at"):
            obj.updated_at = now
        if hasattr(obj, "updated_by"):
            obj.updated_by = request.user

        super().save_model(request, obj, form, change)

    # ----------- DELETE -----------
    def delete_model(self, request, obj):
        self._soft_delete_with_children(obj, request.user)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self._soft_delete_with_children(obj, request.user)

    def _soft_delete_with_children(self, obj, user, visited=None):
        """
        Soft delete the object and recursively its children.
        Handles both ForeignKey (manager) and OneToOne relations.
        """
        if visited is None:
            visited = set()

        if obj in visited:
            return
        visited.add(obj)

        now = timezone.now()

        update_fields = []
    
        if hasattr(obj, "deleted_at"):
            obj.deleted_at = now
            update_fields.append("deleted_at")

        if hasattr(obj, "deleted_by"):
            obj.deleted_by = user
            update_fields.append("deleted_by")

        if update_fields:
            obj.save(update_fields=update_fields)
        else:
            obj.save()

        for rel in obj._meta.related_objects:
            accessor_name = rel.get_accessor_name()
            rel_accessor = getattr(obj, accessor_name, None)
            if rel_accessor is None:
                continue

            if rel.one_to_one:
                if isinstance(rel_accessor, Model):
                    self._soft_delete_with_children(rel_accessor, user, visited)
            else:
                for child in rel_accessor.all():
                    self._soft_delete_with_children(child, user, visited)


class SoftDeletedListFilter(admin.SimpleListFilter):
    """Admin filter for active vs soft deleted records."""
    title = 'Deleted Status'
    parameter_name = 'deleted'

    def lookups(self, request, model_admin):
        return (
            ('active', 'Active'),
            ('inactive', 'Inactive'),
            ('deleted', 'Deleted'),
        )

    def queryset(self, request, queryset):
        value = self.value()
        if value == 'deleted':
            # Soft-deleted objects (deleted_at set)
            return queryset.filter(deleted_at__isnull=False)
        elif value == 'inactive':
            # Not deleted, but marked inactive
            return queryset.filter(deleted_at__isnull=True, is_active=False)
        elif value == 'active':
            # Normal active objects
            return queryset.filter(deleted_at__isnull=True, is_active=True)
        return queryset
    
class CreatedAtFilter(SimpleListFilter):
    title = _('created at')   # Label in the sidebar
    parameter_name = 'created_at'  # Query parameter (?created_at=)

    def lookups(self, request, model_admin):
        """Filter options shown in admin sidebar"""
        return [
            ('today', _('Today')),
            ('yesterday', _('Yesterday')),
            ('7days', _('Past 7 days')),
            ('month', _('This month')),
            ('year', _('This year')),
            ('any', _('Any date')),
        ]

    def queryset(self, request, queryset):
        """Apply filtering based on the selected option"""
        today = date.today()

        if self.value() == 'today':
            return queryset.filter(created_at__date=today)

        elif self.value() == 'yesterday':
            yesterday = today - timedelta(days=1)
            return queryset.filter(created_at__date=yesterday)

        elif self.value() == '7days':
            week_ago = today - timedelta(days=7)
            return queryset.filter(created_at__date__gte=week_ago)

        elif self.value() == 'month':
            return queryset.filter(
                created_at__year=today.year,
                created_at__month=today.month
            )

        elif self.value() == 'year':
            return queryset.filter(created_at__year=today.year)

        # Default (or "Any date")
        return queryset


class DateJoinedFilter(CreatedAtFilter):
    parameter_name = 'date_joined'
    title = _('date joined')

    def queryset(self, request, queryset):
        today = date.today()
        if self.value() == 'today':
            return queryset.filter(date_joined__date=today)
        elif self.value() == 'yesterday':
            yesterday = today - timedelta(days=1)
            return queryset.filter(date_joined__date=yesterday)
        elif self.value() == '7days':
            week_ago = today - timedelta(days=7)
            return queryset.filter(date_joined__date__gte=week_ago)
        elif self.value() == 'month':
            return queryset.filter(
                date_joined__year=today.year,
                date_joined__month=today.month
            )
        elif self.value() == 'year':
            return queryset.filter(date_joined__year=today.year)
        return queryset