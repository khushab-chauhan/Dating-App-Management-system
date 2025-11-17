"""
URL configuration for backend project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include
from django.urls import path

from backend.views import home_view
from transaction.views import AppleIAPWebhookView
from transaction.views import GoogleIAPWebhookView

urlpatterns = [
    path("", home_view, name="home"),
    path("admin/", admin.site.urls),
    path("account/", include("account.urls")),
    path("personas/", include("personas.urls")),
    path("chat/", include("chat.urls")),
    path("voice/", include("voice.urls")),
    path("transaction/", include("transaction.urls")),
    path("webhook/google-iap/", GoogleIAPWebhookView.as_view(), name="google-iap-webhook"),
    path("webhook/apple-iap/", AppleIAPWebhookView.as_view(), name="apple-iap-webhook"),

]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
