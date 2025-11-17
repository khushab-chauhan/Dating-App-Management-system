from django.db import models
from django.utils.translation import gettext_lazy as _


class SubscriptionPlan(models.TextChoices):
    MONTHLY = "monthly", _("Monthly")
    QUARTERLY = "quarterly", _("Quarterly")
    YEARLY = "yearly", _("Yearly")

class Status(models.TextChoices):
    PENDING = "pending", _("Pending")
    ACTIVE = "active", _("Active")
    CANCELED = "canceled", _("Canceled")
    EXPIRED = "expired", _("Expired")
    PAST_DUE = "past_due", _("Past Due")


class AppPlatform(models.TextChoices):
    ANDROID = "android", _("Android")
    IOS = "ios", _("iOS")

# Google Play notification types
class GooglePlayNotificationType(models.IntegerChoices):
    NONE = 0, _("None")
    SUBSCRIPTION_RENEWED = 2, _("Active subscription renewed")
    SUBSCRIPTION_CANCELED = 3, _("Subscription canceled")
    SUBSCRIPTION_PURCHASED = 4, _("New subscription purchased")
    SUBSCRIPTION_RECOVERED = 7, _("Subscription recovered")
    SUBSCRIPTION_EXPIRED = 13, _("Subscription expired")
# Apple notification types

class AppleStoreNotificationType(models.IntegerChoices):
    NONE = 0, _("None")
    SUBSCRIBED = 1, _("New subscription purchased")  # SUBSCRIBED
    DID_RENEW = 2, _("Subscription successfully renewed")  # DID_RENEW
    DID_FAIL_TO_RENEW = 3, _("Subscription failed to renew")  # DID_FAIL_TO_RENEW
    EXPIRED = 4, _("Subscription expired")  # EXPIRED
    CANCEL = 5, _("Subscription canceled")  # CANCEL
    REFUND = 6, _("Refund issued")  # REFUND
    REVOKE = 7, _("Subscription revoked by Apple")  # REVOKE


# One-time product mapping (product_id → token_amount)
ONE_TIME_PRODUCT_MAP = {
    "100_tokens_product": 10,
    "100_token_product": 10,
}

AD_FREE_PRODUCTS = {
    "no_ads_plan_1",
}
ANDROID_ALIASES = {
    "1-month-plan": SubscriptionPlan.MONTHLY,
    "quarterly-plan": SubscriptionPlan.QUARTERLY,
    "annually-plan": SubscriptionPlan.YEARLY,
}

IOS_ALIASES = {
    "1_monthly_plan": SubscriptionPlan.MONTHLY,
    "3_monthly_plan": SubscriptionPlan.QUARTERLY,
    "1_yearly_plan": SubscriptionPlan.YEARLY,
}