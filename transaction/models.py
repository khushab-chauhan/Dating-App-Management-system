import json
import os
import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from account.models import User
from backend.models import BaseModel
from backend.models import SoftDeletionModel
from transaction.enum import ANDROID_ALIASES
from transaction.enum import IOS_ALIASES
from transaction.enum import AppPlatform
from transaction.enum import GooglePlayNotificationType
from transaction.enum import Status
from transaction.enum import SubscriptionPlan


class Subscription(BaseModel,SoftDeletionModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True)
    transaction_id = models.CharField(max_length=255, null=True, blank=True) 
    original_transaction_id = models.CharField(max_length=255, null=True, blank=True)  # iOS
    product_id = models.CharField(max_length=100)
    plan = models.CharField(max_length=20, choices=SubscriptionPlan.choices, null=True, blank=True)
    platform = models.CharField(max_length=20, choices=AppPlatform.choices, default=AppPlatform.ANDROID)
    purchase_token = models.CharField(max_length=500, null=True, blank=True, unique=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    transaction_date = models.DateTimeField(null=True, blank=True)
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    receipt = models.TextField(null=True, blank=True)
    notification_type = models.IntegerField(choices=GooglePlayNotificationType.choices, default=GooglePlayNotificationType.NONE)
    subscription_payload = models.JSONField(null=True, blank=True)
    signed_payload = models.TextField(null=True, blank=True)  # For Apple JWS payload
    last_apple_notification_id = models.CharField(max_length=255, null=True, blank=True) # for apple last notification
    order_id = models.CharField(max_length=255, null=True, blank=True)
    package_name = models.CharField(max_length=255, null=True, blank=True)
    purchase_state = models.IntegerField(default=0)  # 0=purchased, 1=canceled
    auto_renewing = models.BooleanField(default=False)
    acknowledged = models.BooleanField(default=False)
    quantity = models.IntegerField(default=1)
    is_cancel = models.BooleanField(default=False)
    cancel_date = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, null=True, blank=True)
    price = models.CharField(max_length=50, null=True, blank=True, help_text="Subscription price")
    credit = models.IntegerField(null=True, blank=True, help_text="Credits/tokens included in subscription")
    
    def _get_platform_aliases(self):
        """Get the appropriate aliases based on platform"""
        if self.platform == AppPlatform.ANDROID:
            return ANDROID_ALIASES
        elif self.platform == AppPlatform.IOS:
            return IOS_ALIASES
        return {}

    def save(self, *args, **kwargs):
        if self.product_id and not self.plan:
            platform_aliases = self._get_platform_aliases()
            if self.product_id in platform_aliases:
                self.plan = platform_aliases[self.product_id]
        super().save(*args, **kwargs)

    def _get_token_amount(self):
        json_path = os.path.join(settings.BASE_DIR, "pricing.json")  # 👈 use BASE_DIR
        with open(json_path, "r") as f:
            pricing = json.load(f)

        plans = pricing.get("plans", [])
        for plan in plans:
            print(plan["name"], self.plan)
            print("%"*100)
            if plan["name"].lower() == self.plan.lower():
                return plan["tokens"]

        return 0

    def __str__(self):
        return f"{self.user} - {self.product_id} ({self.status})"


class OneTimeProduct(BaseModel,SoftDeletionModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True)
    transaction_id = models.CharField(max_length=255, unique=True)
    product_id = models.CharField(max_length=100)
    platform = models.CharField(max_length=20, choices=AppPlatform.choices, default=AppPlatform.ANDROID)
    purchase_token = models.CharField(max_length=500, unique=True)
    transaction_date = models.DateTimeField(null=True, blank=True)
    receipt = models.TextField(null=True, blank=True)
    product_payload = models.JSONField(null=True, blank=True)
    order_id = models.CharField(max_length=255, null=False, blank=False)
    purchase_state = models.IntegerField(default=0)  # 0=purchased, 1=canceled
    acknowledged = models.BooleanField(default=False)
    quantity = models.IntegerField(default=1)

    def __str__(self):
        return f"{self.user} - {self.product_id}"