# serializers.py
import json

from rest_framework import serializers

from transaction.enum import ANDROID_ALIASES
from transaction.enum import IOS_ALIASES
from transaction.enum import ONE_TIME_PRODUCT_MAP

from .models import AppPlatform
from .models import OneTimeProduct
from .models import Subscription


# ---------- Helpers ----------
def extract_android_data_str(data_android_str):
    try:
        return json.loads(data_android_str) if data_android_str else {}
    except (json.JSONDecodeError, AttributeError, TypeError):
        return {}


def get_platform_aliases(platform):
    if platform == AppPlatform.ANDROID:
        return ANDROID_ALIASES
    elif platform == AppPlatform.IOS:
        return IOS_ALIASES
    return {}


# ---------- Subscription Serializer ----------
class SubscriptionPurchaseSerializer(serializers.Serializer):
    transaction_id = serializers.CharField(required=False, allow_blank=True)
    product_id = serializers.CharField(required=False, allow_blank=True)
    transaction_date = serializers.CharField(required=False, allow_blank=True)
    platform = serializers.ChoiceField(choices=AppPlatform.choices, required=False, allow_blank=True)
    purchase_token = serializers.CharField(required=False, allow_blank=True)
    subscription_payload = serializers.JSONField(required=True)
    credit = serializers.IntegerField(required=False, min_value=0)
    price = serializers.CharField(required=False, allow_blank=True, max_length=50)
    receipt = serializers.CharField(required=False, allow_blank=True)

    def validate(self, data):
        # Handle credit field
        credit = data.get("credit")
        if credit is not None:
            data["credit"] = credit
        else:
            data["credit"] = 0
            
        # Handle price field
        price = data.get("price")
        if price is not None:
            data["price"] = price
        
        subscription_payload = data.get("subscription_payload", {})
        if isinstance(subscription_payload, str):
            try:
                subscription_payload = json.loads(subscription_payload)
            except json.JSONDecodeError:
                raise serializers.ValidationError("Invalid JSON in subscription_payload.")
        elif not isinstance(subscription_payload, dict):
            raise serializers.ValidationError("subscription_payload must be a dict or JSON string.")

        # Detect platform if missing
        platform = data.get("platform") or subscription_payload.get("platform")
        if not platform:
            if "originalTransactionIdentifierIOS" in subscription_payload or "transactionReceipt" in subscription_payload:
                platform = AppPlatform.IOS
            elif "dataAndroid" in subscription_payload or "purchaseToken" in subscription_payload:
                platform = AppPlatform.ANDROID

        if not platform:
            raise serializers.ValidationError("platform is required or could not be auto-detected.")

        data["platform"] = platform

        # -------- ANDROID --------
        android_data = extract_android_data_str(subscription_payload.get("dataAndroid")) if platform == AppPlatform.ANDROID else {}

        # -------- iOS --------
        ios_data = {}
        if platform == AppPlatform.IOS:
            ios_data = {
                "transaction_id": subscription_payload.get("transactionId"),
                "original_transaction_id": subscription_payload.get("originalTransactionIdentifierIOS"),
                "transaction_date": subscription_payload.get("transactionDate"),
                "receipt": subscription_payload.get("transactionReceipt"),
                "product_id": subscription_payload.get("productId"),
            }

        # Transaction ID
        transaction_id = (
            data.get("transaction_id")
            or subscription_payload.get("transactionId")
            or android_data.get("orderId")
            or ios_data.get("transaction_id")
        )
        if not transaction_id:
            raise serializers.ValidationError("transaction_id is required.")
        # if Subscription.objects.filter(transaction_id=transaction_id).exists():
        #     raise serializers.ValidationError("This transaction_id already exists.")
        data["transaction_id"] = transaction_id

        # Purchase Token (small unique value: Android → token, iOS → transaction_id)
        if platform == AppPlatform.IOS:
            purchase_token = ios_data.get("transaction_id")
        else:
            purchase_token = (
                data.get("purchase_token")
                or subscription_payload.get("purchaseToken")
                or android_data.get("purchaseToken")
            )

        if not purchase_token:
            raise serializers.ValidationError("purchase_token is required.")
        data["purchase_token"] = purchase_token

        # Receipt
        if platform == AppPlatform.IOS:
            data["receipt"] = ios_data.get("receipt", "")
        else:
            data["receipt"] = android_data.get("transactionReceipt", "")

        # Transaction Date
        transaction_date = (
            data.get("transaction_date")
            or subscription_payload.get("transactionDate")
            or android_data.get("purchaseTime")
            or ios_data.get("transaction_date")
        )
        if transaction_date:
            data["transaction_date"] = str(transaction_date)

        # Product ID
        product_id = (
            data.get("product_id")
            or subscription_payload.get("productId")
            or android_data.get("productId")
            or ios_data.get("product_id")
        )
        if not product_id:
            raise serializers.ValidationError("product_id is required.")
        data["product_id"] = product_id

        return data



# ---------- One-Time Purchase Serializer ----------
class OneTimePurchaseSerializer(serializers.Serializer):
    transaction_id = serializers.CharField(required=False, allow_blank=True)
    product_id = serializers.CharField(required=False, allow_blank=True)
    transaction_date = serializers.CharField(required=False, allow_blank=True)
    platform = serializers.ChoiceField(choices=AppPlatform.choices, required=False, allow_blank=True)
    purchase_token = serializers.CharField(required=False, allow_blank=True)
    onetime_payload = serializers.JSONField(required=True)
    credit = serializers.IntegerField(required=False, min_value=0)

    # Alternative field names
    transactionId = serializers.CharField(required=False, allow_blank=True)
    productId = serializers.CharField(required=False, allow_blank=True)
    transactionDate = serializers.CharField(required=False, allow_blank=True)
    purchaseToken = serializers.CharField(required=False, allow_blank=True)

    receipt = serializers.CharField(required=False, allow_blank=True)  # <-- carry iOS receipts

    def validate(self, data):
        onetime_payload = data.get("onetime_payload", {})
        if isinstance(onetime_payload, str):
            try:
                onetime_payload = json.loads(onetime_payload)
            except json.JSONDecodeError:
                raise serializers.ValidationError("Invalid JSON in onetime_payload.")
        elif not isinstance(onetime_payload, dict):
            raise serializers.ValidationError("onetime_payload must be a dict or JSON string.")

        credit = data.get("credit", 100)
        data["credit"] = credit if credit else 100

        # Detect platform
        platform = data.get("platform") or onetime_payload.get("platform")
        if not platform:
            # Step 1: default assume iOS if receipt present
            if "transactionReceipt" in onetime_payload:
                platform = AppPlatform.IOS

            # Step 2: override to Android if strong Android markers are present
            if "dataAndroid" in onetime_payload or "purchaseToken" in onetime_payload:
                platform = AppPlatform.ANDROID

        if not platform:
            raise serializers.ValidationError("platform is required or could not be auto-detected.")
        data["platform"] = platform

        # Android data
        android_data = (
            extract_android_data_str(onetime_payload.get("dataAndroid"))
            or extract_android_data_str(onetime_payload.get("transactionReceipt"))
            or {}
        )

        # iOS data
        ios_data = {}
        if platform == AppPlatform.IOS:
            ios_data = {
                "transaction_id": onetime_payload.get("transactionId"),
                "transaction_date": onetime_payload.get("transactionDate"),
                "receipt": onetime_payload.get("transactionReceipt"),
                "product_id": onetime_payload.get("productId"),
            }

        # Normalize core fields
        product_id = (
            data.get("product_id")
            or onetime_payload.get("productId")
            or android_data.get("productId")
            or ios_data.get("product_id")
        )
        transaction_id = (
            data.get("transaction_id")
            or data.get("transactionId")
            or onetime_payload.get("transactionId")
            or android_data.get("orderId")
            or ios_data.get("transaction_id")
        )
        transaction_date = (
            data.get("transaction_date")
            or data.get("transactionDate")
            or onetime_payload.get("transactionDate")
            or android_data.get("purchaseTime")
            or ios_data.get("transaction_date")
        )

        # Purchase token
        if platform == AppPlatform.IOS:
            purchase_token = ios_data.get("transaction_id")  # keep short
        else:
            purchase_token = (
                data.get("purchase_token")
                or data.get("purchaseToken")
                or onetime_payload.get("purchaseToken")
                or android_data.get("purchaseToken")
            )

        # Receipt
        if platform == AppPlatform.IOS:
            data["receipt"] = ios_data.get("receipt", "")
        else:
            data["receipt"] = android_data.get("transactionReceipt", "")

        # Required checks
        if not transaction_id:
            raise serializers.ValidationError("transaction_id is required.")
        if not purchase_token:
            raise serializers.ValidationError("purchase_token is required.")

        # # Duplicate checks
        # if OneTimeProduct.objects.filter(transaction_id=transaction_id).exists():
        #     raise serializers.ValidationError({"transaction_id": "This transaction_id already exists."})
        # if OneTimeProduct.objects.filter(purchase_token=purchase_token).exists():
        #     raise serializers.ValidationError({"purchase_token": "This purchase_token already exists."})

        # Save normalized values
        data["product_id"] = product_id
        data["transaction_id"] = transaction_id
        data["transaction_date"] = str(transaction_date) if transaction_date else None
        data["purchase_token"] = purchase_token
        data["_android_data"] = android_data

        return data

