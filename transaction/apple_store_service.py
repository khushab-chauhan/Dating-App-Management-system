import base64
import logging
import json
import os
from datetime import datetime
from jose import jws, exceptions
from jose.constants import ALGORITHMS
from cryptography.x509 import load_pem_x509_certificate
from django.db import transaction as db_trans
from django.utils import timezone
from django.utils.timezone import make_aware
from django.conf import settings
from dotenv import load_dotenv
from transaction.enum import IOS_ALIASES

from .enum import AppPlatform
from transaction.models import Subscription, Status, OneTimeProduct

load_dotenv()



"""Core Purpose of the Code 
The primary goal of this code is to receive, verify, and process notifications about subscription events from Apple. This allows your application to keep track of a user's subscription status (e.g., active, expired, canceled) in your own database."""
logger = logging.getLogger(__name__)

APPLE_ROOT_CA_URL = "https://www.apple.com/certificateauthority/AppleRootCA-G3.cer"
# TODO: https://chatgpt.com/share/68dccca5-ead4-8012-adc2-ea1352b6a22c we need to implement in this way later when get a time

def get_apple_public_key(x5c_header):
    try:
        cert_pem = f"-----BEGIN CERTIFICATE-----\n{x5c_header[0]}\n-----END CERTIFICATE-----"
        cert = load_pem_x509_certificate(cert_pem.encode("utf-8"))
        return cert.public_key()
    except Exception as e:
        logger.error(f"Error parsing Apple public key from x5c: {e}")
        return None


def verify_jws_signature(signed_payload):
    try:
        header = jws.get_unverified_header(signed_payload)
        x5c = header.get("x5c")
        if not x5c:
            logger.error("No x5c header in JWS.")
            return None

        public_key = get_apple_public_key(x5c)
        if not public_key:
            return None

        decoded_payload = jws.verify(signed_payload, public_key, algorithms=[ALGORITHMS.ES256])
        return json.loads(decoded_payload)

    except exceptions.JOSEError as e:
        logger.error(f"JWS verification failed: {e}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error during JWS verification: {e}")
        return None


def handle_apple_notification(signed_payload):
    """Process Apple IAP subscription & one-time product notifications."""
    notification_data = verify_jws_signature(signed_payload)
    if not notification_data:
        return

    logger.info("Apple IAP notification payload: %s", json.dumps(notification_data, indent=2))

    signed_transaction_info = notification_data.get("data", {}).get("signedTransactionInfo")
    if not signed_transaction_info:
        logger.error("No signedTransactionInfo in notification")
        return

    transaction_info = verify_jws_signature(signed_transaction_info)
    if not transaction_info:
        logger.error("Could not parse transaction_info")
        return

    logger.info("Apple IAP transaction info: %s", json.dumps(transaction_info, indent=2))

    # Verify bundle_id and environment
    bundle_id = transaction_info.get("bundleId")
    environment = transaction_info.get("environment")

    if bundle_id != os.getenv("APPLE_CLIENT_ID"):
        logger.error("BundleId mismatch, ignoring notification.")
        return
    if environment != os.getenv("APPLE_ENVIRONMENT"):
        logger.error("Environment mismatch, ignoring notification.")
        return

    notification_type = notification_data.get("notificationType")
    notification_uuid = notification_data.get("notificationUUID")

    # ✅ Handle ONE-TIME product purchases
    if notification_type == "ONE_TIME_CHARGE":
        return _handle_one_time_product(transaction_info)

    # ✅ Otherwise, handle subscriptions
    return _handle_subscription(transaction_info, notification_type, notification_uuid, notification_data, signed_payload)


def _handle_one_time_product(transaction_info):
    """Create OneTimeProduct record for consumables / non-consumables."""
    transaction_id = transaction_info.get("transactionId")
    product_id = transaction_info.get("productId")
    app_transaction_id = transaction_info.get("appTransactionId")
    purchase_date_ms = transaction_info.get("purchaseDate")

    transaction_date = (
        make_aware(datetime.fromtimestamp(int(purchase_date_ms) / 1000))
        if purchase_date_ms else timezone.now()
    )

    with db_trans.atomic():
        if OneTimeProduct.objects.filter(transaction_id=transaction_id).exists():
            logger.info(f"One-time product already exists for transaction_id={transaction_id}")
            return

        OneTimeProduct.objects.create(
            transaction_id=transaction_id,
            product_id=product_id,
            platform=AppPlatform.IOS,
            purchase_token=transaction_id,
            transaction_date=transaction_date,
            receipt=json.dumps(transaction_info),
            product_payload=transaction_info,
            order_id=app_transaction_id,
            purchase_state=0,
            acknowledged=True,
            quantity=transaction_info.get("quantity", 1),
        )

        logger.info(f"Created OneTimeProduct: transaction_id={transaction_id}, product_id={product_id}, order_id={app_transaction_id}")


def _handle_subscription(transaction_info, notification_type, notification_uuid, notification_data, signed_payload):
    """Update subscription state and apply notification-specific logic."""
    original_transaction_id = transaction_info.get("originalTransactionId")
    auto_renew_status = transaction_info.get("autoRenewStatus", 1)
    product_id = transaction_info.get("productId")
    transaction_id = transaction_info.get("transactionId")

    # Parse dates
    expires_date = None
    if transaction_info.get("expiresDate"):
        expires_date = make_aware(datetime.fromtimestamp(int(transaction_info["expiresDate"]) / 1000))

    start_date = None
    if transaction_info.get("purchaseDate"):
        start_date = make_aware(datetime.fromtimestamp(int(transaction_info["purchaseDate"]) / 1000))

    with db_trans.atomic():
        subscription = Subscription.objects.select_for_update().filter(
            original_transaction_id=original_transaction_id
        ).last()

        if not subscription:
            subscription = Subscription.objects.create(
                original_transaction_id=original_transaction_id,
                transaction_id=transaction_id,
                product_id=product_id,
                platform=AppPlatform.IOS,
                status=Status.PENDING,
                start_date=start_date or timezone.now(),
                end_date=expires_date,
            )
            logger.warning(f"Created new subscription {subscription.id} for original_transaction_id={original_transaction_id}")

        # Idempotency check
        if subscription.last_apple_notification_id == notification_uuid:
            logger.warning(f"Duplicate notification {notification_uuid} for subscription {subscription.id}, ignoring.")
            return

        # ✅ Always sync core fields
        subscription.last_apple_notification_id = notification_uuid
        subscription.transaction_id = transaction_id
        subscription.product_id = product_id
        subscription.subscription_payload = notification_data
        subscription.signed_payload = signed_payload
        subscription.auto_renewing = bool(auto_renew_status)

        # ✅ Always overwrite start_date with the latest purchaseDate
        if start_date:
            subscription.start_date = start_date
        else:
            subscription.start_date = timezone.now()

        # ✅ Always update end_date if provided
        if expires_date:
            subscription.end_date = expires_date
        
        # ✅ Always update plan based on product_id
        
        subscription.plan = IOS_ALIASES.get(product_id)

        # ✅ Handle status transitions
        if notification_type == "SUBSCRIBED":
            subscription.status = Status.ACTIVE
            logger.info(f"Subscription {subscription.id} marked as ACTIVE from SUBSCRIBED event")

        elif notification_type == "DID_RENEW":
            subscription.status = Status.ACTIVE
            # Grant tokens
            if subscription.user:
                subscription.user.tokens += subscription._get_token_amount()
                subscription.user.save()
            logger.info(f"Subscription {subscription.id} renewed and marked as ACTIVE")

        elif notification_type in ["EXPIRED", "GRACE_PERIOD_EXPIRED"]:
            subscription.status = Status.EXPIRED
            logger.info(f"Subscription {subscription.id} marked as EXPIRED")

        elif notification_type in ["DID_FAIL_TO_RENEW", "BILLING_RETRY"]:
            subscription.status = Status.PAST_DUE
            if subscription.end_date and subscription.end_date < timezone.now():
                subscription.end_date = timezone.now()
            logger.info(f"Subscription {subscription.id} marked as PAST_DUE")

        elif notification_type in ["CANCEL", "REFUND", "REFUND_DECLINED"]:
            subscription.status = Status.CANCELED
            if subscription.end_date and subscription.end_date < timezone.now():
                subscription.end_date = timezone.now()
        else:
            logger.warning(f"Unhandled Apple notificationType: {notification_type}")

        subscription.save()
        logger.info(f"Subscription {subscription.id} updated → status={subscription.status}, notification={notification_uuid}")
