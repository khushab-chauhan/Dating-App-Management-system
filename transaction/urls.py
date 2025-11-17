from django.urls import path

from .views import CancelSubscriptionAPIView, OneTimePurchaseAPIView
from .views import SubscriptionPurchaseAPIView
from .views import PricingView

urlpatterns = [
    path("subscription/buy/", SubscriptionPurchaseAPIView.as_view(), name="subscription-list"),
    path('purchase/tokens/', OneTimePurchaseAPIView.as_view(), name='purchase-tokens'),
    path("pricing/", PricingView.as_view(), name="pricing"),
    path("subscription/cancel/", CancelSubscriptionAPIView.as_view(), name="cancel-subscription"),
]
