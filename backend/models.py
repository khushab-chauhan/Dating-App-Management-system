from django.conf import settings
from django.db import models
from django.utils import timezone


class BaseModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,  # ✅ allow empty before first save
        related_name="%(app_label)s_%(class)s_created_by",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,  # ✅ allow empty before first save
        related_name="%(app_label)s_%(class)s_updated_by",
    )

    class Meta:
        abstract = True


class SoftDeletionManager(models.Manager):
    def get_queryset(self):
        """Default queryset excludes soft-deleted rows."""
        return super().get_queryset().filter(deleted_at__isnull=True)

    def all_with_deleted(self):
        """Return all rows, including soft-deleted."""
        return super().get_queryset()

    def only_deleted(self):
        """Return only soft-deleted rows."""
        return super().get_queryset().filter(deleted_at__isnull=False)


class SoftDeletionModel(models.Model):
    deleted_at = models.DateTimeField(blank=True, null=True,default=None)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="deleted_%(class)s_set",
    )
    is_active = models.BooleanField(default=True)

    objects = SoftDeletionManager()

    class Meta:
        abstract = True

    def delete(self, user=None, using=None, keep_parents=False):
        """Soft delete: mark as deleted instead of removing from DB."""
        self.deleted_at = timezone.now()
        if user:
            self.deleted_by = user
        self.is_active = False
        self.save(update_fields=["deleted_at", "deleted_by", "is_active"])

        # 🔥 Cascade soft delete for related children
        for relation in self._meta.related_objects:
            if relation.on_delete.__name__ in ["CASCADE", "DO_NOTHING"]:
                accessor_name = relation.get_accessor_name()
                related_manager = getattr(self, accessor_name, None)

                if related_manager is not None:
                    # Handle reverse FK & O2O relations
                    if hasattr(related_manager, "all"):
                        for child in related_manager.all():
                            if isinstance(child, SoftDeletionModel):
                                child.delete(user=user)
                    else:
                        # OneToOne relation
                        if isinstance(related_manager, SoftDeletionModel):
                            related_manager.delete(user=user)

    def hard_delete(self, using=None, keep_parents=False):
        """Permanently delete from DB."""
        super().delete(using=using, keep_parents=keep_parents)