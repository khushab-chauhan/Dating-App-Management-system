from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import AppleSignInView
from .views import ChangePasswordView
from .views import CustomTokenObtainPairView
from .views import DeleteAccountView
from .views import FacebookLoginView
from .views import FacebookSignInView
from .views import FBAuthCallBack
from .views import GoogleAuthCallBack
from .views import GoogleLoginView
from .views import GoogleSignInView
from .views import GuestLoginView
from .views import WebGuestLoginView
from .views import IncrementSubscriptionVisitView
from .views import MixedTokenRefreshView
from .views import PasswordResetConfirmView
from .views import RegisterView
from .views import ResetPasswordApiView
from .views import SessionView
from .views import UserEventCreateView
from .views import UserLogoutView
from .views import UserProfileView
from .views import UserReportIssueCreateView
from .views import UserSettingView

urlpatterns = [
    path("register/", RegisterView.as_view(), name="signup"),
    path("login/", CustomTokenObtainPairView.as_view(), name="login"),
    path("guest-login/", GuestLoginView.as_view(), name="guest-login"),
    path("web-guest-login/", WebGuestLoginView.as_view(), name="web-guest-login"),
    path('refresh/', MixedTokenRefreshView.as_view(), name='token_refresh'),
    path("profile/", UserProfileView.as_view(), name="profile-edit"),
    path("password/change/", ChangePasswordView.as_view(), name="password-change"),
    path("password/reset/", ResetPasswordApiView.as_view(), name="password-reset"),
    path("password/reset/confirm/", PasswordResetConfirmView.as_view(), name="password-reset-confirm"),
    path("google/signin/", GoogleSignInView.as_view(), name="google-signin"),
    path("google/login/", GoogleLoginView.as_view(), name="google-login"),
    path("google/callback/", GoogleAuthCallBack.as_view(), name="google-callback"),
    path("facebook/signin/", FacebookSignInView.as_view(), name="facebook-signin"),
    path("facebook/login/", FacebookLoginView.as_view(),name="facebook-login"),
    path("facebook/callback/", FBAuthCallBack.as_view(), name="facebook-callback"),
    path("apple/signin/", AppleSignInView.as_view(), name="apple-signin"),
    path("logout/", UserLogoutView.as_view(), name="user-logout"),
    path("delete-account/", DeleteAccountView.as_view(), name="delete-account"),
    path("session/", SessionView.as_view(), name="session"),
    path("report/", UserReportIssueCreateView.as_view(), name="create-report"),
    path("settings/", UserSettingView.as_view(), name="user-settings"),
    path("subscription/visit/", IncrementSubscriptionVisitView.as_view(), name="subscription-visit"),
    path("events/", UserEventCreateView.as_view(), name="user-events"),




]

