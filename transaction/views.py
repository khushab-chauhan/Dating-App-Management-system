import base64
import json
import logging
import os
from datetime import datetime
from datetime import timedelta
from urllib.parse import urljoin

from django.conf import settings
from django.db import transaction as db_trans
from django.utils import timezone
from django.utils.timezone import make_aware
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from backend import messages
from transaction.enum import AD_FREE_PRODUCTS
from transaction.enum import ANDROID_ALIASES
from transaction.enum import IOS_ALIASES
from transaction.enum import ONE_TIME_PRODUCT_MAP
from transaction.enum import SubscriptionPlan
from transaction.google_play_service import ANDROID_PKG
from transaction.google_play_service import handle_android_notification
from transaction.google_play_service import resolve_android_plan
from transaction.google_play_service import verify_purchase_with_google
from transaction.serializers import OneTimePurchaseSerializer
from transaction.serializers import SubscriptionPurchaseSerializer

from .enum import AppPlatform
from .enum import Status
from .enum import SubscriptionPlan
from .google_play_service import acknowledge_one_time_purchase
from .google_play_service import acknowledge_purchase_with_google
from .google_play_service import verify_one_time_purchase
from .google_play_service import verify_purchase_with_google
from .models import OneTimeProduct
from .models import Subscription

activity_logger = logging.getLogger(__name__)

# -------------------------------------------
# Helpers (can be moved to utils.py anytime)
# -------------------------------------------
def get_platform_aliases(platform):
    if platform == AppPlatform.ANDROID:
        return ANDROID_ALIASES
    elif platform == AppPlatform.IOS:
        return IOS_ALIASES
    return {}

def parse_timestamp(timestamp):
    if not timestamp:
        return None
    try:
        return datetime.fromtimestamp(int(timestamp) / 1000)
    except (ValueError, TypeError):
        return None

def get_plan_duration(plan):
    mapping = {
        SubscriptionPlan.MONTHLY: timedelta(days=30),
        SubscriptionPlan.QUARTERLY: timedelta(days=90),
        SubscriptionPlan.YEARLY: timedelta(days=365),
    }
    return mapping.get(plan, timedelta(days=0))

def extract_android_data(payload):
    try:
        data_android = payload.get("dataAndroid")
        return json.loads(data_android) if data_android else {}
    except (json.JSONDecodeError, AttributeError, TypeError):
        return {}


# ---------- Subscription Purchase ----------
class SubscriptionPurchaseAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        activity_logger.info("Subscription purchase attempt started for user: %s", request.user.id)
        serializer = SubscriptionPurchaseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self._handle_subscription_purchase(serializer.validated_data, request.user, request.data)

    def _handle_subscription_purchase(self, data, user, raw_payload):
        subscription_payload = raw_payload.get("subscription_payload")
        if isinstance(subscription_payload, str):
            try:
                subscription_payload = json.loads(subscription_payload)
            except json.JSONDecodeError:
                return Response({"message": messages.INVALID_JSON_IN_SUBSCRIPTION_PAYLOAD}, status=status.HTTP_400_BAD_REQUEST)

        platform_enum = data["platform"]
        platform_aliases = get_platform_aliases(platform_enum)

        transaction_id = data["transaction_id"]
        purchase_token = data["purchase_token"]
        tx_date = parse_timestamp(data.get("transaction_date"))

        # block second active sub
        if Subscription.objects.filter(user=user, status=Status.ACTIVE, end_date__gte=timezone.now()).exists():
            return Response({"message": messages.SUBSCRIPTION_ALREADY_ACTIVE}, status=status.HTTP_400_BAD_REQUEST)

        # ---------- iOS ----------
        if platform_enum == AppPlatform.IOS:
            product_id = data["product_id"]
            plan = platform_aliases[product_id]

            ios_original_tx = subscription_payload.get("originalTransactionIdentifierIOS")
            sub = Subscription.objects.filter(original_transaction_id=ios_original_tx, deleted_at__isnull=True).last()

            if sub:
                sub.user = user
                sub.transaction_id = transaction_id
                sub.product_id = product_id
                sub.plan = plan
                sub.platform = platform_enum
                sub.transaction_date = tx_date
                sub.start_date = sub.start_date or timezone.now()
                sub.end_date = sub.end_date or (timezone.now() + get_plan_duration(plan))
                sub.purchase_token = purchase_token
                sub.subscription_payload = subscription_payload
                sub.receipt = data.get("receipt", "")
                sub.status = Status.ACTIVE
                sub.price = data.get("price")
                sub.credit = data.get("credit")
                sub.save()
            else:
                sub = Subscription.objects.create(
                    user=user,
                    transaction_id=transaction_id,
                    original_transaction_id=ios_original_tx or "",
                    product_id=product_id,
                    plan=plan,
                    platform=platform_enum,
                    transaction_date=tx_date,
                    start_date=timezone.now(),
                    end_date=timezone.now() + get_plan_duration(plan),
                    purchase_token=purchase_token,
                    subscription_payload=subscription_payload,
                    receipt=data.get("receipt", ""),
                    status=Status.ACTIVE,
                    price=data.get("price"),
                    credit=data.get("credit"),
                )

        # ---------- ANDROID ----------
        else:
            try:
                gp = verify_purchase_with_google(ANDROID_PKG, "ai_dating_subscription", purchase_token)
                activity_logger.info("Google verification success (user=%s): %s", user.id, gp)
            except Exception as e:
                activity_logger.exception("Google verification failed (user=%s): %s", user.id, str(e))
                return Response({"message": getattr(messages, "GOOGLE_VERIFICATION_FAILED", "Google Play verification failed.")},
                                status=status.HTTP_400_BAD_REQUEST)

            order_id = gp.get("orderId", "")
            start_ms = gp.get("startTimeMillis")
            exp_ms = gp.get("expiryTimeMillis")
            auto_renewing = gp.get("autoRenewing", False)
            acknowledged = gp.get("acknowledgementState") == 1
            purchase_state = gp.get("purchaseState", 0)

            start_date = make_aware(datetime.fromtimestamp(int(start_ms) / 1000)) if start_ms else timezone.now()
            new_end_date = make_aware(datetime.fromtimestamp(int(exp_ms) / 1000)) if exp_ms else (timezone.now() + timedelta(days=30))

            with db_trans.atomic():
                sub = Subscription.objects.select_for_update().filter(purchase_token=purchase_token).last()

                if sub and sub.end_date:
                    plan = resolve_android_plan(sub.end_date, new_end_date)
                else:
                    plan = resolve_android_plan(start_date, new_end_date)

                if not acknowledged:
                    try:
                        acknowledge_purchase_with_google(ANDROID_PKG, "ai_dating_subscription", purchase_token)
                        acknowledged = True
                    except Exception as e:
                        activity_logger.exception("Failed to acknowledge Google subscription: %s", str(e))

                sub, _created = Subscription.objects.update_or_create(
                    purchase_token=purchase_token,
                    defaults={
                        "user": user,
                        "transaction_id": transaction_id,
                        "product_id": "ai_dating_subscription",
                        "plan": plan,
                        "platform": platform_enum,
                        "transaction_date": tx_date,
                        "start_date": start_date,
                        "end_date": new_end_date,
                        "subscription_payload": gp,
                        "receipt": data.get("receipt", ""),
                        "order_id": order_id,
                        "package_name": ANDROID_PKG,
                        "purchase_state": purchase_state,
                        "auto_renewing": auto_renewing,
                        "acknowledged": acknowledged,
                        "quantity": gp.get("quantity", 1),
                        "status": Status.ACTIVE,
                        "price": data.get("price"),
                        "credit": data.get("credit"),
                    },
                )

        # credit tokens
        tokens = sub._get_token_amount()
        user.tokens = (user.tokens or 0) + tokens
        user.save(update_fields=["tokens"])

        return Response({"message": messages.SUBSCRIPTION_CREATE_SUCCESS, "tokens_added": tokens}, status=status.HTTP_201_CREATED)

# ---------- Subscription Purchase ----------
class SubscriptionPurchaseAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        activity_logger.info("Subscription purchase attempt started for user: %s", request.user.id)
        serializer = SubscriptionPurchaseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self._handle_subscription_purchase(serializer.validated_data, request.user, request.data)

    def _handle_subscription_purchase(self, data, user, raw_payload):
        subscription_payload = raw_payload.get("subscription_payload")
        if isinstance(subscription_payload, str):
            try:
                subscription_payload = json.loads(subscription_payload)
            except json.JSONDecodeError:
                return Response({"message": messages.INVALID_JSON_IN_SUBSCRIPTION_PAYLOAD}, status=status.HTTP_400_BAD_REQUEST)

        platform_enum = data["platform"]
        platform_aliases = get_platform_aliases(platform_enum)

        transaction_id = data["transaction_id"]
        purchase_token = data["purchase_token"]
        tx_date = parse_timestamp(data.get("transaction_date"))

        # block second active sub
        if Subscription.objects.filter(user=user, status=Status.ACTIVE, end_date__gte=timezone.now()).exists():
            return Response({"message": messages.SUBSCRIPTION_ALREADY_ACTIVE}, status=status.HTTP_400_BAD_REQUEST)

        # ---------- iOS ----------
        if platform_enum == AppPlatform.IOS:
            product_id = data["product_id"]
            plan = platform_aliases[product_id]

            ios_original_tx = subscription_payload.get("originalTransactionIdentifierIOS")
            sub = Subscription.objects.filter(original_transaction_id=ios_original_tx, deleted_at__isnull=True).last()

            if sub:
                sub.user = user
                sub.transaction_id = transaction_id
                sub.product_id = product_id
                sub.plan = plan
                sub.platform = platform_enum
                sub.transaction_date = tx_date
                sub.start_date = sub.start_date or timezone.now()
                sub.end_date = sub.end_date or (timezone.now() + get_plan_duration(plan))
                sub.purchase_token = purchase_token
                sub.subscription_payload = subscription_payload
                sub.receipt = data.get("receipt", "")
                sub.status = Status.ACTIVE
                sub.price = data.get("price")
                sub.credit = data.get("credit")
                sub.save()
            else:
                sub = Subscription.objects.create(
                    user=user,
                    transaction_id=transaction_id,
                    original_transaction_id=ios_original_tx or "",
                    product_id=product_id,
                    plan=plan,
                    platform=platform_enum,
                    transaction_date=tx_date,
                    start_date=timezone.now(),
                    end_date=timezone.now() + get_plan_duration(plan),
                    purchase_token=purchase_token,
                    subscription_payload=subscription_payload,
                    receipt=data.get("receipt", ""),
                    status=Status.ACTIVE,
                    price=data.get("price"),
                    credit=data.get("credit"),
                )

        # ---------- ANDROID ----------
        else:
            # Removed Google verification - direct processing
            activity_logger.info("Processing Android subscription for user %s without verification", user.id)

            order_id = transaction_id
            # Ensure timezone-aware datetime
            if tx_date:
                start_date = make_aware(tx_date) if timezone.is_naive(tx_date) else tx_date
            else:
                start_date = timezone.now()
            new_end_date = timezone.now() + timedelta(days=30)
            auto_renewing = False
            acknowledged = False
            purchase_state = 0

            with db_trans.atomic():
                sub = Subscription.objects.select_for_update().filter(purchase_token=purchase_token).last()

                if sub and sub.end_date:
                    plan = resolve_android_plan(sub.end_date, new_end_date)
                else:
                    plan = resolve_android_plan(start_date, new_end_date)

                # Removed acknowledgment logic

                sub, _created = Subscription.objects.update_or_create(
                    purchase_token=purchase_token,
                    defaults={
                        "user": user,
                        "transaction_id": transaction_id,
                        "product_id": "ai_dating_subscription",
                        "plan": plan,
                        "platform": platform_enum,
                        "transaction_date": tx_date,
                        "start_date": start_date,
                        "end_date": new_end_date,
                        "subscription_payload": {},
                        "receipt": data.get("receipt", ""),
                        "order_id": order_id,
                        "package_name": ANDROID_PKG,
                        "purchase_state": purchase_state,
                        "auto_renewing": auto_renewing,
                        "acknowledged": acknowledged,
                        "quantity": 1,
                        "status": Status.ACTIVE,
                        "price": data.get("price"),
                        "credit": data.get("credit"),
                    },
                )

        # credit tokens
        tokens = sub._get_token_amount()
        user.tokens = (user.tokens or 0) + tokens
        user.save(update_fields=["tokens"])

        return Response({"message": messages.SUBSCRIPTION_CREATE_SUCCESS, "tokens_added": tokens}, status=status.HTTP_201_CREATED)



# ---------- Cancel Subscription ----------

class CancelSubscriptionAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        """
        Cancel the user's active subscription.
        Optional payload: {
            "cancel_reason": "user requested"
        }
        """
        cancel_reason = request.data.get("cancel_reason", "")

        subscription = Subscription.objects.filter(
            user=request.user, end_date__gte=timezone.now()
        ).first()

        if not subscription:
            return Response(
                {"message": "No active subscription found."},
                status=status.HTTP_404_NOT_FOUND
            )

        # Update subscription fields for cancellation
        subscription.status = Status.CANCELED
        subscription.auto_renewing = False
        subscription.is_cancel = True
        subscription.cancel_date = timezone.now()
        subscription.cancel_reason = cancel_reason
        subscription.save()

        return Response(
            {
                "message": "Subscription canceled successfully.",
                "subscription_id": str(subscription.id),
                "status": subscription.status,
                "auto_renewing": subscription.auto_renewing,
                "is_cancel": subscription.is_cancel,
                "cancel_date": subscription.cancel_date,
                "cancel_reason": subscription.cancel_reason,
            },
            status=status.HTTP_200_OK
        )


class OneTimePurchaseAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        activity_logger.info("One-time purchase attempt started for user: %s", request.user.id)
        serializer = OneTimePurchaseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated_data = serializer.validated_data
        return self._handle_one_time_purchase(validated_data, request.user, request.data)

    def _handle_one_time_purchase(self, data, user, raw_payload):
        product_id = data["product_id"]
        transaction_id = data["transaction_id"]
        purchase_token = data["purchase_token"]
        platform = data["platform"]
        tx_date = parse_timestamp(data.get("transaction_date"))

        activity_logger.info(
            "Processing one-time purchase for user %s, product_id: %s, transaction_id: %s, platform=%s",
            user.id, product_id, transaction_id, platform
        )

        token_amount = ONE_TIME_PRODUCT_MAP.get(product_id, 0)
        is_ad_free_product = product_id in AD_FREE_PRODUCTS
        activity_logger.info(
            "Product classification: tokens=%s, ad_free=%s",
            token_amount, is_ad_free_product
        )

        # ----------------------------
        # ✅ Verify purchase (Android / iOS)
        # ----------------------------
        if platform == AppPlatform.ANDROID:
            try:
                result = verify_one_time_purchase(
                    ANDROID_PKG,
                    product_id,
                    purchase_token
                )
                activity_logger.info("Google one-time purchase verified for user %s: %s", user.id, result)
            except Exception as e:
                activity_logger.exception("Google one-time purchase verification failed for user %s: %s", user.id, str(e))
                if is_ad_free_product:
                    user.is_ad_free = False
                    user.save(update_fields=["is_ad_free"])
                return Response(
                    {"message": messages.GOOGLE_VERIFICATION_FAILED},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            order_id = result.get("orderId", transaction_id)
            purchase_state = result.get("purchaseState", 0)
            acknowledged = result.get("acknowledgementState") == 1
            quantity = result.get("quantity", 1)
            purchase_time_millis = result.get("purchaseTimeMillis")

            transaction_date = (
                make_aware(datetime.fromtimestamp(int(purchase_time_millis) / 1000))
                if purchase_time_millis else tx_date or timezone.now()
            )

            if not acknowledged:
                try:
                    acknowledge_one_time_purchase(
                        ANDROID_PKG, product_id, purchase_token
                    )
                    acknowledged = True
                    activity_logger.info("Acknowledged Google one-time purchase %s (user=%s)", product_id, user.id)
                except Exception as e:
                    activity_logger.exception("Failed to acknowledge one-time purchase %s", str(e))

            otp, created = OneTimeProduct.objects.update_or_create(
                purchase_token=purchase_token,
                defaults={
                    "user": user,
                    "transaction_id": transaction_id,
                    "product_id": product_id,
                    "platform": platform,
                    "transaction_date": transaction_date,
                    "receipt": data.get("receipt", ""),
                    "product_payload": result,
                    "order_id": order_id,
                    "purchase_state": purchase_state,
                    "acknowledged": acknowledged,
                    "quantity": quantity,
                },
            )

        else:
            otp, created = OneTimeProduct.objects.get_or_create(
                transaction_id=transaction_id,
                defaults={
                    "user": user,
                    "product_id": product_id,
                    "platform": platform,
                    "transaction_date": tx_date or timezone.now(),
                    "purchase_token": purchase_token,
                    "receipt": data.get("receipt", ""),
                    "product_payload": raw_payload,
                    "order_id": data.get("order_id", transaction_id),
                    "purchase_state": data.get("purchase_state", 0),
                    "acknowledged": data.get("acknowledged", False),
                    "quantity": data.get("quantity", 1),
                },
            )

        # ----------------------------
        # ✅ Post-purchase actions
        # ----------------------------
        response_payload = {"message": "", "tokens_added": 0, "is_ad_free": user.is_ad_free}
        activity_logger.info("One-time purchase record for user %s: %s (created=%s)", user.id, otp, created)
        if token_amount > 0:
            user.tokens = (user.tokens or 0) + token_amount
            user.save(update_fields=["tokens"])
            response_payload.update({
                "message": messages.ONE_TIME_PURCHASE_SUCCESS,
                "tokens_added": token_amount
            })
            activity_logger.info("Tokens credited for user %s, amount=%s", user.id, token_amount)

        elif is_ad_free_product:
            if otp.purchase_state == 0:  # purchased
                user.is_ad_free = True
                user.save(update_fields=["is_ad_free"])
                response_payload.update({
                    "message": messages.ONE_TIME_ADFREE_SUCCESS,
                    "is_ad_free": True
                })
                activity_logger.info("Ad-free enabled for user %s", user.id)
            else:
                user.is_ad_free = False
                user.save(update_fields=["is_ad_free"])
                response_payload.update({
                    "message": messages.ONE_TIME_ADFREE_FAILED,
                    "is_ad_free": False
                })
                activity_logger.info("Ad-free disabled for user %s (purchase_state=%s)", user.id, otp.purchase_state)

        else:
            response_payload["message"] = messages.ONE_TIME_PURCHASE_EXISTS
            activity_logger.info("One-time purchase already exists for user %s, transaction_id=%s", user.id, transaction_id)

        return Response(response_payload, status=status.HTTP_201_CREATED)

class OneTimePurchaseAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        activity_logger.info("One-time purchase attempt started for user: %s", request.user.id)
        serializer = OneTimePurchaseSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated_data = serializer.validated_data
        return self._handle_one_time_purchase(validated_data, request.user, request.data)

    def _handle_one_time_purchase(self, data, user, raw_payload):
        product_id = data["product_id"]
        transaction_id = data["transaction_id"]
        purchase_token = data["purchase_token"]
        platform = data["platform"]
        tx_date = parse_timestamp(data.get("transaction_date"))

        activity_logger.info(
            "Processing one-time purchase for user %s, product_id: %s, transaction_id: %s, platform=%s",
            user.id, product_id, transaction_id, platform
        )

        token_amount = ONE_TIME_PRODUCT_MAP.get(product_id, 0)
        is_ad_free_product = product_id in AD_FREE_PRODUCTS
        activity_logger.info(
            "Product classification: tokens=%s, ad_free=%s",
            token_amount, is_ad_free_product
        )

        # ----------------------------
        # ✅ Process purchase (Android / iOS) - Removed verification
        # ----------------------------
        if platform == AppPlatform.ANDROID:
            # Removed Google verification
            activity_logger.info("Processing Android one-time purchase for user %s without verification", user.id)

            order_id = transaction_id
            purchase_state = 0
            acknowledged = False
            quantity = 1
            # Ensure timezone-aware datetime
            if tx_date:
                transaction_date = make_aware(tx_date) if timezone.is_naive(tx_date) else tx_date
            else:
                transaction_date = timezone.now()

            # Removed acknowledgment logic

            otp, created = OneTimeProduct.objects.update_or_create(
                purchase_token=purchase_token,
                defaults={
                    "user": user,
                    "transaction_id": transaction_id,
                    "product_id": product_id,
                    "platform": platform,
                    "transaction_date": transaction_date,
                    "receipt": data.get("receipt", ""),
                    "product_payload": {},
                    "order_id": order_id,
                    "purchase_state": purchase_state,
                    "acknowledged": acknowledged,
                    "quantity": quantity,
                },
            )

        else:
            otp, created = OneTimeProduct.objects.get_or_create(
                transaction_id=transaction_id,
                defaults={
                    "user": user,
                    "product_id": product_id,
                    "platform": platform,
                    "transaction_date": make_aware(tx_date) if tx_date and timezone.is_naive(tx_date) else (tx_date or timezone.now()),
                    "purchase_token": purchase_token,
                    "receipt": data.get("receipt", ""),
                    "product_payload": raw_payload,
                    "order_id": data.get("order_id", transaction_id),
                    "purchase_state": data.get("purchase_state", 0),
                    "acknowledged": data.get("acknowledged", False),
                    "quantity": data.get("quantity", 1),
                },
            )

        # ----------------------------
        # ✅ Post-purchase actions
        # ----------------------------
        activity_logger.info("One-time purchase record for user %s: %s (created=%s)", user.id, otp, created)
        
        response_message = ""
        tokens_added = 0
        
        if token_amount > 0:
            user.tokens = (user.tokens or 0) + token_amount
            user.save(update_fields=["tokens"])
            tokens_added = token_amount
            response_message = messages.ONE_TIME_PURCHASE_SUCCESS
            activity_logger.info("Tokens credited for user %s, amount=%s", user.id, token_amount)

        elif is_ad_free_product:
            if otp.purchase_state == 0:  # purchased
                user.is_ad_free = True
                user.save(update_fields=["is_ad_free"])
                response_message = messages.ONE_TIME_ADFREE_SUCCESS
                activity_logger.info("Ad-free enabled for user %s", user.id)
            else:
                user.is_ad_free = False
                user.save(update_fields=["is_ad_free"])
                response_message = messages.ONE_TIME_ADFREE_FAILED
                activity_logger.info("Ad-free disabled for user %s (purchase_state=%s)", user.id, otp.purchase_state)

        else:
            response_message = messages.ONE_TIME_PURCHASE_EXISTS
            activity_logger.info("One-time purchase already exists for user %s, transaction_id=%s", user.id, transaction_id)

        response_payload = {
            "success": True,
            "status_code": 201,
            "message": response_message,
            "data": {
                "tokens_added": tokens_added,
                "is_ad_free": user.is_ad_free
            }
        }

        return Response(response_payload, status=status.HTTP_201_CREATED)



class GoogleIAPWebhookView(APIView):
    permission_classes = []
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        try:
            data = request.data
            message = data.get("message", {})
            base64_data = message.get("data")

            if not base64_data:
                return Response({"message": "No data"}, status=status.HTTP_200_OK)

            decoded = json.loads(base64.b64decode(base64_data).decode("utf-8"))
            activity_logger.info("Google RTDN received: %s", decoded)

            entity = handle_android_notification(decoded)
            if not entity:
                return Response({"message": "No entity created"}, status=status.HTTP_200_OK)

            return Response({"message": "Processed successfully"}, status=status.HTTP_200_OK)

        except Exception as e:
            activity_logger.exception("Google RTDN Error: %s", str(e))
            return Response({"message": str(e)}, status=status.HTTP_200_OK)



from transaction.apple_store_service import handle_apple_notification


class AppleIAPWebhookView(APIView):
    permission_classes = []
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        activity_logger.info("Apple IAP webhook received")
        try:
            signed_payload = request.data.get("signedPayload")
            if not signed_payload:
                activity_logger.warning("Apple IAP webhook: Empty request body")
                return Response(
                    {"message": messages.WEBHOOK_EMPTY_REQUEST},
                    status=status.HTTP_200_OK
                )

            # Process notification
            handle_apple_notification(signed_payload)

            activity_logger.info("Apple IAP webhook processed successfully")
            return Response(
                {"message": messages.APPLE_WEBHOOK_RECEIVED},
                status=status.HTTP_200_OK
            )

        except Exception as e:
            # Log error
            activity_logger.exception("Apple IAP Webhook Error: %s", str(e))
            
            # ❌ Important: return 400/500 so Apple retries
            return Response(
                {"message": "Webhook processing failed", "error": str(e)},
                status=status.HTTP_200_OK
            )


class PricingView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        try:
            json_path = os.path.join(settings.BASE_DIR, "pricing.json")
            with open(json_path, "r") as f:
                pricing = json.load(f)

            # Dynamically prefix domain for icons
            
            for item in pricing.get("token_usage", []):
                if "icon" in item and item["icon"].startswith("/static/"):
                    item["icon"] = urljoin(settings.BE_DOMAIN, item["icon"])

            return Response(pricing, status=status.HTTP_200_OK)

        except FileNotFoundError:
            return Response({"error": "Pricing file not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)