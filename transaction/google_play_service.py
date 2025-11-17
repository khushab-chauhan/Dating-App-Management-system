import base64
import json
import logging
import os
from datetime import datetime
from transaction.enum import SubscriptionPlan

from django.db import transaction
from django.db import transaction as db_trans
from django.utils import timezone
from django.utils.timezone import make_aware
from dotenv import load_dotenv
from google.oauth2 import service_account
from googleapiclient.discovery import build
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from transaction.enum import AppPlatform

from .models import OneTimeProduct  # adjust to your project
from .models import Status
from .models import Subscription

activity_logger = logging.getLogger("iap")
logger = logging.getLogger(__name__)

load_dotenv()

# Env config
ANDROID_PKG = os.getenv("ANDROID_PKG")
SCOPES = [
    scope.strip()
    for scope in os.getenv("GOOGLE_SCOPES", "").split(",")
    if scope.strip()
]
CREDENTIALS_PATH = os.getenv("GOOGLE_CREDENTIALS_PATH")

logger.info(f"Google Play Service initialized with package: {ANDROID_PKG} credentials: {CREDENTIALS_PATH} scopes: {SCOPES}")
# ---------------------------
# Google Play API Helpers
# ---------------------------

def build_client():
    credentials = service_account.Credentials.from_service_account_file(
        os.getenv("GOOGLE_CREDENTIALS_PATH"),
        scopes=["https://www.googleapis.com/auth/androidpublisher"]
    )
    return build("androidpublisher", "v3", credentials=credentials)


def verify_one_time_purchase(package_name: str, product_id: str, purchase_token: str):
    """
    Calls Google Play Developer API to verify one-time product purchase state.
    """
    client = build_client()
    request = client.purchases().products().get(
        packageName=package_name,
        productId=product_id,
        token=purchase_token,
    )
    return request.execute()


def acknowledge_one_time_purchase(package_name: str, product_id: str, purchase_token: str):
    """
    Acknowledges a Google Play one-time product purchase.
    """
    client = build_client()
    request = client.purchases().products().acknowledge(
        packageName=package_name,
        productId=product_id,
        token=purchase_token,
        body={"developerPayload": "acknowledged by backend"},
    )
    return request.execute()

def verify_purchase_with_google(package_name: str, subscription_id: str, purchase_token: str):
    """
    Calls Google Play Developer API to verify subscription purchase state.
    Always use the base subscriptionId (e.g. 'ai_dating_subscription').
    """
    logger.info(f"Verifying Google Play subscription: package={package_name}, subscription_id={subscription_id}, token={purchase_token}")
    client = build_client()
    request = client.purchases().subscriptions().get(
        packageName=package_name,
        subscriptionId=subscription_id,
        token=purchase_token,
    )
    return request.execute()

def acknowledge_purchase_with_google(package_name: str, subscription_id: str, purchase_token: str):
    """
    Acknowledges a Google Play subscription purchase.
    """
    client = build_client()
    request = client.purchases().subscriptions().acknowledge(
        packageName=package_name,
        subscriptionId=subscription_id,
        token=purchase_token,
        body={"developerPayload": "acknowledged by backend"},
    )
    return request.execute()


def handle_android_notification(decoded: dict):
    """Main entry point for Android RTDN messages."""
    subscription_note = decoded.get("subscriptionNotification")
    one_time_note = decoded.get("oneTimeProductNotification")

    if subscription_note:
        return _handle_android_subscription(decoded, subscription_note)

    if one_time_note:
        return _handle_android_one_time(decoded, one_time_note)

    logger.warning("Unhandled Android RTDN type: %s", decoded)
    return None


def resolve_android_plan(start_date, end_date, previous_end_date=None):
    if not end_date:
        return None

    if previous_end_date:
        # Renewal case → use delta between last expiry and new expiry
        duration_days = (end_date - previous_end_date).days
    elif start_date:
        # First-time purchase
        duration_days = (end_date - start_date).days
    else:
        return None

    if duration_days <= 31:
        return SubscriptionPlan.MONTHLY
    elif duration_days <= 94:
        return SubscriptionPlan.QUARTERLY
    else:
        return SubscriptionPlan.YEARLY


def _handle_android_subscription(decoded, subscription_note):
    notification_type = subscription_note.get("notificationType")
    purchase_token = subscription_note.get("purchaseToken")

    if not purchase_token:
        logger.warning("Missing purchase_token in subscription RTDN")
        return None

    try:
        gp = verify_purchase_with_google(ANDROID_PKG, "ai_dating_subscription", purchase_token)
        logger.info("Verified Google subscription: %s", gp)
    except Exception as e:
        logger.exception("Failed to verify Google subscription: %s", e)
        return None

    order_id = gp.get("orderId")
    start_ms = gp.get("startTimeMillis")
    exp_ms = gp.get("expiryTimeMillis")
    auto_renewing = gp.get("autoRenewing", False)
    acknowledged = gp.get("acknowledgementState") == 1
    purchase_state = gp.get("purchaseState", 0)

    start_date = make_aware(datetime.fromtimestamp(int(start_ms) / 1000)) if start_ms else timezone.now()
    new_end_date = make_aware(datetime.fromtimestamp(int(exp_ms) / 1000)) if exp_ms else None

    if not acknowledged:
        try:
            acknowledge_purchase_with_google(ANDROID_PKG, "ai_dating_subscription", purchase_token)
            acknowledged = True
        except Exception as e:
            logger.exception("Failed to acknowledge Google subscription: %s", e)

    with db_trans.atomic():
        sub = Subscription.objects.select_for_update().filter(purchase_token=purchase_token).last()

        # --- Resolve plan ---
        if sub and sub.end_date and new_end_date:
            # Renewal case → use delta between old end_date and new one
            duration_days = (new_end_date - sub.end_date).days
            plan = resolve_android_plan(sub.end_date, new_end_date)
        else:
            # First time purchase
            plan = resolve_android_plan(start_date, new_end_date)

        if not sub:
            sub = Subscription.objects.create(
                purchase_token=purchase_token,
                product_id="ai_dating_subscription",
                plan=plan,
                platform=AppPlatform.ANDROID,
                status=Status.PENDING,
                start_date=start_date,
                end_date=new_end_date,
            )

        sub.plan = plan
        sub.order_id = order_id
        sub.auto_renewing = auto_renewing
        sub.acknowledged = acknowledged
        sub.purchase_state = purchase_state
        sub.start_date = start_date
        sub.end_date = new_end_date
        sub.subscription_payload = gp
        sub.notification_type = notification_type

        if notification_type in [1, 2, 4, 7]:
            sub.status = Status.ACTIVE
        elif notification_type in [3, 12]:
            sub.status = Status.CANCELED
        elif notification_type == 13:
            sub.status = Status.EXPIRED

        # grant tokens only on renewal
        if notification_type == 2 and sub.user:
            sub.user.tokens += sub._get_token_amount()
            sub.user.save()

        sub.save()
        return sub



def _handle_android_one_time(decoded, otp_note):
    purchase_token = otp_note.get("purchaseToken")
    product_id = otp_note.get("sku")

    if not purchase_token or not product_id:
        logger.warning("Missing purchase_token or product_id in one-time RTDN")
        return None

    try:
        result = verify_one_time_purchase(
            os.getenv("ANDROID_PKG"),
            product_id,
            purchase_token
        )
        logger.info(f"Verified Google one-time purchase: {result}")
    except Exception as e:
        logger.exception(f"Failed to verify Google one-time purchase: {e}")
        return None

    order_id = result.get("orderId", purchase_token)
    acknowledged = result.get("acknowledgementState") == 1
    purchase_state = result.get("purchaseState", 0)
    purchase_time_millis = result.get("purchaseTimeMillis")

    transaction_date = (
        make_aware(datetime.fromtimestamp(int(purchase_time_millis) / 1000))
        if purchase_time_millis else timezone.now()
    )

    if not acknowledged:
        try:
            acknowledge_one_time_purchase(
                os.getenv("ANDROID_PKG"), product_id, purchase_token
            )
            acknowledged = True
            logger.info(f"Acknowledged one-time purchase {product_id}, token={purchase_token}")
        except Exception as e:
            logger.exception(f"Failed to acknowledge one-time purchase: {e}")

    with db_trans.atomic():
        otp = OneTimeProduct.objects.filter(purchase_token=purchase_token).last()

        notification_id = decoded.get("eventTimeMillis")


        if not otp:
            otp = OneTimeProduct.objects.create(
                transaction_id=purchase_token,
                product_id=product_id,
                platform=AppPlatform.ANDROID,
                purchase_token=purchase_token,
                transaction_date=transaction_date,
                receipt=result,
                product_payload=result,
                order_id=order_id,
                purchase_state=purchase_state,
                acknowledged=acknowledged,
                quantity=result.get("quantity", 1),
            )
            logger.info(f"Created new one-time product {otp.id} for token={purchase_token}")

        return otp
