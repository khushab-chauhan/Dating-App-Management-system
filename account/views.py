import logging

import jwt
import requests
from django.conf import settings
from django.db import transaction
from django.shortcuts import redirect
from django.utils.decorators import method_decorator
from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_req
from google.oauth2 import id_token
from google.oauth2 import id_token as google_id_token
from jwt.algorithms import RSAAlgorithm
from rest_framework import generics
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.tokens import TokenError
from rest_framework_simplejwt.views import TokenObtainPairView
from rest_framework_simplejwt.views import TokenViewBase

from account.authentication import GuestAndUserJWTAuthentication
from account.permission import IsAuthenticatedUserOrGuest
from account.serializers import ChangePasswordSerializer
from account.serializers import GuestLoginSerializer
from account.serializers import PasswordResetConfirmSerializer
from account.serializers import RegisterSerializer
from account.serializers import ResetPasswordSerializer
from account.serializers import UserDetailSerializer
from account.serializers import UserProfileEditSerializer
from account.serializers import WebGuestLoginSerializer
# from account.utils import test_send_fcm_notification
from backend import messages
from backend.decorators import with_geoip
from personas.serializers import AvatarReadSerializer
from personas.utils import migrate_guest_avatars

from .models import GuestUser
from .models import User
from .models import UserReportIssue
from .models import UserSetting
from .serializers import AppleSignInSerializer
from .serializers import CustomLoginSerializer
from .serializers import FacebookSignInSerializer
from .serializers import GoogleSignInSerializer
from .serializers import MixedTokenRefreshSerializer
from .serializers import ResetPasswordSerializer
from .serializers import UserEventSerializer
from .serializers import UserLoginSerializer
from .serializers import UserReportIssueSerializer
from .utils import can_migrate_avatars
from .utils import upsert_fcm_device_for_user

activity_logger = logging.getLogger(__name__)

@method_decorator(with_geoip, name="dispatch")
class WebGuestLoginView(generics.CreateAPIView):
    """API view for web-based guest user login/registration."""
    serializer_class = WebGuestLoginSerializer
    permission_classes = [AllowAny]
    authentication_classes = []

    def create(self, request, *args, **kwargs):
        activity_logger.info("Web guest login attempt started.")
        country = getattr(request, "user_country", None)
        activity_logger.info("Country detected: %s", country)
        
        serializer = self.get_serializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        
        result = serializer.save()
        guest_user = result['guest_user']
        refresh_token = result['refresh']
        access_token = result['access']
        created = result['created']

        if created:
            guest_user.source = request.source
            guest_user.country = country
            guest_user.save()

        user_data = {
            "id": str(guest_user.id),
            "email": None,
            "full_name": "Guest User",
            "date_joined": None,
            "profile_image": None,
            "tokens": 0,
            "total_tokens": 0,
            "isUserSubscribeOnce": False,
            "isCurrentlyEnabledSubscription": False,
            "free_public_avatars": guest_user.setting.free_public_avatars if hasattr(guest_user, "setting") else False,
            "user_type": "guest",
            "is_interested" : guest_user.is_interested,
            "device_id": guest_user.device_id,
            "device_type": guest_user.device_type,
            "created_at": guest_user.created_at.isoformat(),
            "last_activity": guest_user.last_activity.isoformat(),
        }

        response_data = {
            "refresh": refresh_token,
            "access": access_token,
            "guest_user": user_data,
            "avatar": {},
            "message": messages.GUEST_LOGIN_SUCCESS if created else messages.GUEST_LOGIN_EXISTING,
        }
        
        first_avatar = guest_user.guest_avatar_mappings.first()
        if first_avatar:
            activity_logger.info("First avatar found for guest user %s: %s", guest_user.id, first_avatar.avatar.id)
            avatar = first_avatar.avatar
            response_data["avatar"] = AvatarReadSerializer(avatar, context={"request": request}).data
        activity_logger.info("Web guest login successful with response data: %s", response_data)
        return Response(response_data, status=status.HTTP_200_OK)


@method_decorator(with_geoip, name="dispatch")
class GuestLoginView(generics.CreateAPIView):
    """API view for guest user login/registration"""
    serializer_class = GuestLoginSerializer
    permission_classes = [AllowAny]
    authentication_classes = [] 
    
    def create(self, request, *args, **kwargs):
        activity_logger.info("Guest login attempt started.")
        country = getattr(request, "user_country", None)
        activity_logger.info("Country detected: %s", country)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        
        result = serializer.save()
        guest_user = result['guest_user']
        refresh_token = result['refresh']
        access_token = result['access']
        created = result['created']
        if created:
            guest_user.source = request.source
            guest_user.country = country
            guest_user.save()
        # Log the guest login
        activity_logger.info(
            f"Guest user {'created' if created else 'logged in'}: {guest_user.device_id}"
        )
        
        response_data = {
            "refresh": refresh_token,
            "access": access_token,
            "guest_user": {
                "id": str(guest_user.id),
                "device_id": guest_user.device_id,
                "device_type": guest_user.device_type,
                "created_at": guest_user.created_at.isoformat(),
                "is_interested" : guest_user.is_interested,
                "last_activity": guest_user.last_activity.isoformat(),
            },
            "avatar": {},
            "message": messages.GUEST_LOGIN_SUCCESS if created else messages.GUEST_LOGIN_EXISTING,
        }
        
        first_avatar = guest_user.guest_avatar_mappings.first()
        if first_avatar:
            activity_logger.info("First avatar found for guest user %s: %s", guest_user.id, first_avatar.avatar.id)
            avatar = first_avatar.avatar
            response_data["avatar"] = AvatarReadSerializer(avatar, context={"request": request}).data
        return Response(response_data, status=status.HTTP_200_OK)


@method_decorator(with_geoip, name="dispatch")
class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    authentication_classes = [] 

    def create(self, request, *args, **kwargs):
        activity_logger.info("User registration attempt started.")
        country = getattr(request, "user_country", None)
        serializer = self.get_serializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        user.country = country
        user.save(update_fields=["country"])
        activity_logger.info("New user registered: %s", user.id)
        avatar_ids = migrate_guest_avatars(request, user)
        refresh = RefreshToken.for_user(user)
        
        data = {
            "refresh": str(refresh),
            "access": str(refresh.access_token),
            "user": UserDetailSerializer(user, context={"request": request}).data,
            "avatar": AvatarReadSerializer(user.avatars.get(id=avatar_ids[0]), context={"request": request}).data if avatar_ids else {},
            "message": messages.USER_CREATION_SUCCESS,
        }
        activity_logger.info("User registration successful: %s", user.id)
        return Response(data, status=status.HTTP_201_CREATED)


@method_decorator(with_geoip, name="dispatch")
class CustomTokenObtainPairView(TokenObtainPairView):
    permission_classes = [AllowAny]
    serializer_class = CustomLoginSerializer
    authentication_classes = [] 
    
    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["request"] = self.request
        return ctx

    def post(self, request, *args, **kwargs):
        activity_logger.info("User login attempt started.")
        country = getattr(request, "user_country", None)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = serializer.user
        user.country = country
        user.save(update_fields=["country"])
        refresh = RefreshToken.for_user(user)
        # Default values
        avatar_data = {}
        migrated_avatar = None

        # 1. Try migration if eligible
        if can_migrate_avatars(user):
            avatar_ids = migrate_guest_avatars(request, user)
            if avatar_ids:
                activity_logger.info("Migrating avatar for user %s", user.id)
                migrated_avatar = user.avatars.get(id=avatar_ids[0])
                avatar_data = AvatarReadSerializer(migrated_avatar, context={"request": request}).data

        # 2. If no migrated avatar → fallback to last avatar
        if not avatar_data:
            last_avatar = user.avatars.last()
            if last_avatar:
                activity_logger.info("Using last avatar for user %s", user.id)
                avatar_data = AvatarReadSerializer(last_avatar, context={"request": request}).data

        data = {
            "refresh": str(refresh),
            "access": str(refresh.access_token),
            "user": UserDetailSerializer(user, context={"request": request}).data,
            "avatar": avatar_data,
            "message": messages.LOGIN_SUCCESS,
        }
        activity_logger.info("User login successful: %s", user.id)
        return Response(data, status=status.HTTP_200_OK)



class UserProfileView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return self.request.user

    def get_serializer_class(self):
        # Use edit serializer for PUT/PATCH, detail serializer for GET
        if self.request.method in ("PUT", "PATCH"):
            return UserProfileEditSerializer
        return UserDetailSerializer

    def retrieve(self, request, *args, **kwargs):
        activity_logger.info("Fetching profile for user: %s", request.user.id)
        user = self.get_object()
        data = UserDetailSerializer(user, context={"request": request}).data
        response_data = {"message": messages.PROFILE_FETCH_SUCCESS, **data}
        activity_logger.info("Profile fetched successfully for user: %s", request.user.id)
        return Response(
            response_data,
            status=status.HTTP_200_OK,)

    def update(self, request, *args, **kwargs):
        activity_logger.info("Updating profile for user: %s", request.user.id)
        partial = kwargs.pop("partial", True)
        instance = self.get_object()

        ser = self.get_serializer(instance, data=request.data, partial=partial)
        ser.is_valid(raise_exception=True)
        self.perform_update(ser)

        # fresh representation
        user_payload = UserDetailSerializer(instance, context={"request": request}).data
        response_data = {"message": messages.PROFILE_UPDATE_SUCCESS, **user_payload}
        activity_logger.info("Profile updated successfully for user: %s", request.user.id)
        return Response(
            response_data,
            status=status.HTTP_200_OK,
        )

class ChangePasswordView(generics.UpdateAPIView):
    serializer_class = ChangePasswordSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return self.request.user  # DRF needs it, but we don't actually use it

    def update(self, request, *args, **kwargs):
        activity_logger.info("Password change attempt for user: %s", request.user.id)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        activity_logger.info("Password changed successfully for user: %s", request.user.id)
        return Response(
            {
                "message": messages.PASSWORD_CHANGED_SUCCESS,
            },
            status=status.HTTP_200_OK,
        )

class ResetPasswordApiView(generics.CreateAPIView):
    permission_classes = [AllowAny]
    serializer_class = ResetPasswordSerializer
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        activity_logger.info("Password reset requested for email: %s", request.data.get("email"))
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        res = ser.save()
        activity_logger.info("Password reset email processed for email: %s", request.data.get("email"))
        # Always respond success to prevent email enumeration
        return Response(
            {"message": messages.PASSWORD_RESET_EMAIL_SENT},
            status=status.HTTP_200_OK,
        )

class PasswordResetConfirmView(generics.CreateAPIView):
    permission_classes = [AllowAny]
    serializer_class = PasswordResetConfirmSerializer
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        activity_logger.info("Password reset confirmation attempt.")
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        ser.save()
        activity_logger.info("Password reset successfully.")
        return Response({"message": messages.PASSWORD_RESET_SUCCESS}, status=200)


class UserLogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        activity_logger.info("Logout attempt for user: %s", request.user.id)
        refresh_token = request.data.get("refresh")

        if not refresh_token:
            activity_logger.warning("Logout failed: Missing refresh token for user: %s", request.user.id)
            return Response({
                "message": messages.LOGOUT_MISSING_TOKEN,
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            activity_logger.debug("Blacklisting token for user: %s", request.user.id)
            token = RefreshToken(refresh_token)
            token.blacklist()
            activity_logger.info("User logged out successfully: %s", request.user.id)
            return Response({
                "message": messages.LOGOUT_SUCCESS,
            }, status=status.HTTP_200_OK)
        except TokenError:
            activity_logger.error("Logout failed: Invalid token for user: %s", request.user.id)
            return Response({
                "message": messages.LOGOUT_FAILED,
            }, status=status.HTTP_400_BAD_REQUEST)


class DeleteAccountView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request):
        activity_logger.info("Account deletion attempt for user: %s", request.user.id)
        user = request.user

        # Blacklist ALL outstanding tokens for the user
        try:
            activity_logger.debug("Blacklisting all tokens for user: %s", user.id)
            outstanding_tokens = OutstandingToken.objects.filter(user=user)
            for token in outstanding_tokens:
                try:
                    BlacklistedToken.objects.get_or_create(token=token)
                except Exception:
                    continue  # Skip if token is already blacklisted or any other issue
        except Exception:
            activity_logger.error("Account deletion failed: Error blacklisting tokens for user: %s", user.id)
            return Response({
                "message": messages.ACCOUNT_DELETE_FAILED,
            }, status=status.HTTP_400_BAD_REQUEST)

        # Delete the user
        user.delete()
        activity_logger.info("Account deleted successfully for user: %s", user.id)
         # Optionally, send a confirmation email about account deletion here
        return Response({
            "message": messages.ACCOUNT_DELETE_SUCCESS,
        }, status=status.HTTP_200_OK)


@method_decorator(with_geoip, name="dispatch")
class GoogleSignInView(generics.GenericAPIView):
    serializer_class = GoogleSignInSerializer
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        country = getattr(request, "user_country", None)
        activity_logger.info("Google sign-in attempt started.")

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        token = serializer.validated_data["token"]
        fcm_token = serializer.validated_data.get("fcm_token")  # may be None
        device_id = serializer.validated_data["device_id"]
        device_type = serializer.validated_data["device_type"]
        client_id = settings.GOOGLE_CLIENT_ID

        try:
            user_info = id_token.verify_oauth2_token(token, google_req.Request(), client_id)
            activity_logger.debug("Google token verified successfully: %s", user_info)
        except (ValueError, GoogleAuthError) as e:
            activity_logger.error("Invalid Google token: %s", str(e))
            return Response(
                data={"message": messages.SSO_INVALID_GOOGLE_TOKEN},
                status=400,
            )

        email = user_info.get("email", "payal+1@example.com")
        google_account_id = user_info.get("sub", "fdsfsdfsdfsdfsdf")
        first_name = user_info.get("given_name", "ABCD") or ""
        last_name = user_info.get("family_name", "xyz") or ""

        activity_logger.info("Google user info extracted: email=%s, sub=%s", email, google_account_id)

        if not email:
            activity_logger.warning("Google token missing email claim.")
            return Response(
                data={"message": messages.SSO_GOOGLE_TOKEN_MISSING_EMAIL_CLAIM},
                status=400,
            )

        try:
            user = User.objects.all_with_deleted().filter(email=email).first()
            if user:
                if user.deleted_at is not None:
                    # Reactivate the soft-deleted user (only the user object)
                    user.deleted_at = None
                    user.deleted_by = None
                    user.is_active = True
                    user.tokens = 0
                    user.used_tokens = 0
                    user.google_account_id = google_account_id
                    if not user.full_name and first_name and last_name:
                        user.full_name = f"{first_name} {last_name}".strip()
                    user.save(update_fields=["deleted_at", "deleted_by", "is_active", "google_account_id", "full_name", "tokens", "used_tokens"])
                    activity_logger.info("Soft-deleted user reactivated: %s", user.id)
                else:
                    activity_logger.info("Existing active user found: %s", user.id)
            else:
                # Create a new user if no soft-deleted or active user exists
                user = User.objects.create_google_user(
                    email=email,
                    google_account_id=google_account_id,
                    full_name=f"{first_name} {last_name}".strip(),
                )
                user.save()
                user.country = country
                user.source = request.source
                user.save(update_fields=["country", "source"])
                activity_logger.info("New Google user created: %s", user.id)

        except Exception as e:
            activity_logger.error("Error during Google sign-in: %s", str(e))
            return Response(
                data={"message": messages.SSO_GOOGLE_SIGNIN_FAILED},
                status=500,
            )

        # Upsert/register the device for push notifications
        upsert_fcm_device_for_user(
            user=user,
            registration_token=fcm_token,
            device_id=device_id,
            device_type=device_type,
        )
        activity_logger.debug("Device registered for user %s: %s", user.id, device_id)

        refresh = RefreshToken.for_user(user)

        avatar_data = {}
        migrated_avatar = None

        if can_migrate_avatars(user):
            activity_logger.info("Checking avatar migration for user %s", user.id)
            avatar_ids = migrate_guest_avatars(request, user)
            if avatar_ids:
                migrated_avatar = user.avatars.get(id=avatar_ids[0])
                avatar_data = AvatarReadSerializer(migrated_avatar, context={"request": request}).data
                activity_logger.info("Migrated avatar assigned for user %s", user.id)

        if not avatar_data:
            last_avatar = user.avatars.last()
            if last_avatar:
                avatar_data = AvatarReadSerializer(last_avatar, context={"request": request}).data
                activity_logger.info("Fallback to last avatar for user %s", user.id)

        data = {
            "refresh": str(refresh),
            "access": str(refresh.access_token),
            "avatar": avatar_data,
            "user": UserDetailSerializer(user, context={"request": request}).data,
            "message": messages.LOGIN_SUCCESS,
        }

        activity_logger.info("Google login successful for user %s", user.id)
        return Response(data, status=200)


# ---------- GOOGLE ----------

class GoogleLoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        state = request.GET.get("state", "")  # you can generate & store CSRF state
        url = (
            "https://accounts.google.com/o/oauth2/v2/auth"
            f"?client_id={settings.GOOGLE_CLIENT_ID}"
            f"&redirect_uri={settings.GOOGLE_REDIRECT_URI}"
            "&response_type=code"
            "&scope=openid%20email%20profile"
            f"&state={state}"
        )
        activity_logger.info(f"Google Redirection URL : {url}")
        return Response(
            {"data": {"url": url}, "message": messages.GOOGLE_REDIRECT_URL_GENERATED},
            status=status.HTTP_200_OK,
        )


class GoogleAuthCallBack(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @transaction.atomic
    def get(self, request, *args, **kwargs):
        activity_logger.info("Google OAuth callback received.")
        code = request.query_params.get("code")
        if not code:
            return Response({"message": messages.GOOGLE_AUTH_CODE_NOT_FOUND}, status=400)

        # Exchange code for tokens
        token_res = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri": settings.GOOGLE_REDIRECT_URI,
                "grant_type": "authorization_code",
            },
            timeout=10,
        ).json()

        access_token = token_res.get("access_token")
        id_token_jwt = token_res.get("id_token")
        if not access_token or not id_token_jwt:
            activity_logger.error(f"Google token exchange failed: {token_res}")
            return Response({"message": messages.GOOGLE_TOKEN_EXCHANGE_FAILED}, status=400)

        # Verify id_token (optional but recommended)
        try:
            info = google_id_token.verify_oauth2_token(
                id_token_jwt, google_req.Request(), settings.GOOGLE_CLIENT_ID
            )
            activity_logger.debug("Google ID token verified: %s", info)
        except (ValueError, GoogleAuthError):
            activity_logger.error("Invalid Google ID token.")
            return Response({"message": messages.GOOGLE_INVALID_TOKEN}, status=400)

        email = info.get("email", "").lower().strip()
        sub = info.get("sub")  # Google account id
        given = info.get("given_name", "")
        fam = info.get("family_name", "")
        full_name = (given + " " + fam).strip()

        user = (User.objects.filter(google_account_id=sub).first()
                or User.objects.filter(email=email).first())

        if user:
            if not user.is_active:
                user.is_active = True
            if not user.google_account_id:
                user.google_account_id = sub
            if full_name and not user.full_name:
                user.full_name = full_name
            user.save()
            activity_logger.info(f"Existing Google user logged in: {email}")
        else:
            user = User.objects.create_google_user(
                email=email,
                google_account_id=sub,
                full_name=full_name,
            )
            activity_logger.info(f"New Google user created: {email}")

        refresh = RefreshToken.for_user(user)
        frontend_url = f"{settings.DOMAIN_URL}?access_token={refresh.access_token}&refresh_token={refresh}&email={email}&auth_type=google"
        return redirect(frontend_url)


# ---------- FACEBOOK ----------
@method_decorator(with_geoip, name="dispatch")
class FacebookSignInView(generics.GenericAPIView):
    serializer_class = FacebookSignInSerializer
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        country = getattr(request, "user_country", None)
        activity_logger.info("Country detected: %s", country)
        activity_logger.info("Facebook sign-in attempt started.")

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        access_token = serializer.validated_data["token"]
        fcm_token = serializer.validated_data.get("fcm_token")
        device_id = serializer.validated_data["device_id"]
        device_type = serializer.validated_data["device_type"]

        # Validate token with Facebook Graph API
        debug_url = f"https://graph.facebook.com/me?fields=id,name,email&access_token={access_token}"
        resp = requests.get(debug_url)

        if resp.status_code != 200:
            activity_logger.error("Invalid Facebook token: %s", resp.text)
            return Response(
                {"message": messages.SSO_INVALID_FACEBOOK_TOKEN},
                status=400,
            )

        fb_data = resp.json()
        activity_logger.debug("Facebook user info: %s", fb_data)

        email = fb_data.get("email", "pyr@default.com")
        full_name = fb_data.get("name", "abcd")
        fb_account_id = fb_data.get("id")

        if not email:
            activity_logger.warning("Facebook token missing email claim.")
            return Response(
                {"message": messages.SSO_FACEBOOK_TOKEN_MISSING_EMAIL_CLAIM},
                status=400,
            )

        # Find or create user
        try:
            user = User.objects.all_with_deleted().filter(email=email).first()
            if user:
                if user.deleted_at is not None:
                    # Reactivate the soft-deleted user (only the user object)
                    user.deleted_at = None
                    user.deleted_by = None
                    user.is_active = True
                    user.tokens = 0
                    user.used_tokens = 0
                    user.fb_account_id = fb_account_id
                    if not user.full_name and full_name:
                        user.full_name = full_name.strip()
                    user.save(update_fields=["deleted_at", "deleted_by", "is_active", "fb_account_id", "full_name", "tokens", "used_tokens"])
                    activity_logger.info("Soft-deleted user reactivated: %s", user.id)
                else:
                    activity_logger.info("Existing active user found: %s", user.id)
            else:
                # Create a new user if no soft-deleted or active user exists
                user = User.objects.create_facebook_user(
                    email=email,
                    full_name=full_name.strip(),
                )
                user.save()
                user.country = country
                user.source = request.source
                user.save(update_fields=["country", "source"])
                activity_logger.info("New Facebook user created: %s", user.id)

        except Exception as e:
            activity_logger.error("Error during Facebook sign-in: %s", str(e))
            return Response(
                {"message": messages.SSO_FACEBOOK_SIGNIN_FAILED},
                status=500,
            )

        # Register device for push notifications
        upsert_fcm_device_for_user(
            user=user,
            registration_token=fcm_token,
            device_id=device_id,
            device_type=device_type,
        )
        activity_logger.debug("Device registered for user %s: %s", user.id, device_id)

        # JWT tokens
        refresh = RefreshToken.for_user(user)

        avatar_data = {}
        migrated_avatar = None

        if can_migrate_avatars(user):
            activity_logger.info("Checking avatar migration for user %s", user.id)
            avatar_ids = migrate_guest_avatars(request, user)
            if avatar_ids:
                migrated_avatar = user.avatars.get(id=avatar_ids[0])
                avatar_data = AvatarReadSerializer(migrated_avatar, context={"request": request}).data
                activity_logger.info("Migrated avatar assigned for user %s", user.id)

        if not avatar_data:
            last_avatar = user.avatars.last()
            if last_avatar:
                avatar_data = AvatarReadSerializer(last_avatar, context={"request": request}).data
                activity_logger.info("Fallback to last avatar for user %s", user.id)

        data = {
            "refresh": str(refresh),
            "access": str(refresh.access_token),
            "avatar": avatar_data,
            "user": UserDetailSerializer(user, context={"request": request}).data,
            "message": messages.LOGIN_SUCCESS,
        }

        activity_logger.info("Facebook login successful for user %s", user.id)
        return Response(data, status=200)


class FacebookLoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        state = request.GET.get("state", "")
        url = (
            "https://www.facebook.com/v21.0/dialog/oauth"
            f"?client_id={settings.FB_CLIENT_ID}"
            f"&redirect_uri={settings.FB_REDIRECT_URI}"
            "&scope=email,public_profile"
            f"&state={state}"
        )
        activity_logger.info(f"Facebook Redirection URL : {url}")
        return Response(
            {"data": {"url": url}, "message": messages.FACEBOOK_REDIRECT_URL_GENERATED},
            status=status.HTTP_200_OK,
        )


class FBAuthCallBack(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @transaction.atomic
    def get(self, request, *args, **kwargs):
        activity_logger.info("Facebook OAuth callback received.")
        code = request.query_params.get("code")
        if not code:
            return Response({"message": messages.FACEBOOK_AUTH_CODE_NOT_FOUND}, status=400)

        # Exchange code for access token
        token_params = {
            "client_id": settings.FB_CLIENT_ID,
            "redirect_uri": settings.FB_REDIRECT_URI,
            "client_secret": settings.FB_CLIENT_SECRET,
            "code": code,
        }
        token_res = requests.get(
            "https://graph.facebook.com/v21.0/oauth/access_token",
            params=token_params,
            timeout=10,
        ).json()

        access_token = token_res.get("access_token")
        if not access_token:
            activity_logger.error(f"Facebook token exchange failed: {token_res}")
            return Response({"message": messages.FACEBOOK_TOKEN_EXCHANGE_FAILED}, status=400)

        # Fetch user info
        user_info_res = requests.get(
            "https://graph.facebook.com/me",
            params={"fields": "id,name,email", "access_token": access_token},
            timeout=10,
        ).json()

        email = (user_info_res.get("email") or "").lower().strip()
        full_name = user_info_res.get("name", "")

        if not email:
            # Facebook sometimes doesn't return email if not verified/permission denied.
            return Response({"message": messages.FACEBOOK_EMAIL_NOT_FOUND}, status=400)

        user = User.objects.filter(email=email).first()
        if user:
            if not user.is_active:
                user.is_active = True
            # Optionally store fb id somewhere if your model had a field
            user.save()
            activity_logger.info(f"Existing Facebook user logged in: {email}")
        else:
            user = User.objects.create_facebook_user(
                email=email,
                full_name=full_name,
            )
            activity_logger.info(f"New Facebook user created: {email}")

        refresh = RefreshToken.for_user(user)
        frontend_url = f"{settings.DOMAIN_URL}?access_token={refresh.access_token}&refresh_token={refresh}&email={email}&auth_type=facebook"
        return redirect(frontend_url)


class AppleSignInView(generics.GenericAPIView):
    serializer_class = AppleSignInSerializer
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        identity_token = serializer.validated_data["identity_token"]
        fcm_token = serializer.validated_data.get("fcm_token")
        device_id = serializer.validated_data["device_id"]
        device_type = serializer.validated_data["device_type"]

        activity_logger.info("Apple sign-in attempt started.")

        try:
            user_info = self.verify_apple_token(identity_token)
            activity_logger.debug("Apple token verified successfully: %s", user_info)
        except Exception as e:
            activity_logger.error("Invalid Apple token: %s", str(e))
            return Response({"message": "Invalid Apple identity token"}, status=400)

        apple_user_id = user_info.get("sub")
        email = user_info.get("email")

        if not apple_user_id:
            return Response({"message": "Apple token missing user id"}, status=400)

        try:
            user = None
            if email:
                user = User.objects.all_with_deleted().filter(email=email).first()
            else:
                user = User.objects.all_with_deleted().filter(apple_account_id=apple_user_id).first()

            if user:
                if user.deleted_at is not None:
                    # Reactivate the soft-deleted user
                    user.deleted_at = None
                    user.deleted_by = None
                    user.is_active = True
                    user.tokens = 0
                    user.used_tokens = 0
                    user.apple_account_id = apple_user_id
                    user.save(update_fields=["deleted_at", "deleted_by", "is_active", "apple_account_id", "tokens", "used_tokens"])
                    activity_logger.info("Soft-deleted Apple user reactivated: %s", user.id)
                else:
                    # Ensure apple_account_id is set
                    if not getattr(user, "apple_account_id", None):
                        user.apple_account_id = apple_user_id
                        user.save(update_fields=["apple_account_id"])
                    activity_logger.info("Existing active Apple user found: %s", user.id)
            else:
                # Create a new Apple user
                user = User.objects.create_apple_user(
                    email=email,
                    apple_account_id=apple_user_id,
                )
                user.save()
                activity_logger.info("New Apple user created: %s", user.id)

        except Exception as e:
            activity_logger.error("Error during Apple sign-in: %s", str(e))
            return Response({"message": "Apple sign-in failed"}, status=500)

        # Register device
        upsert_fcm_device_for_user(
            user=user,
            registration_token=fcm_token,
            device_id=device_id,
            device_type=device_type,
        )

        refresh = RefreshToken.for_user(user)
        
        avatar_data = {}
        migrated_avatar = None

        if can_migrate_avatars(user):
            activity_logger.info("Checking avatar migration for user %s", user.id)
            avatar_ids = migrate_guest_avatars(request, user)
            if avatar_ids:
                migrated_avatar = user.avatars.get(id=avatar_ids[0])
                avatar_data = AvatarReadSerializer(migrated_avatar, context={"request": request}).data
                activity_logger.info("Migrated avatar assigned for user %s", user.id)

        if not avatar_data:
            last_avatar = user.avatars.last()
            if last_avatar:
                avatar_data = AvatarReadSerializer(last_avatar, context={"request": request}).data
                activity_logger.info("Fallback to last avatar for user %s", user.id)

        return Response(
            {
                "refresh": str(refresh),
                "access": str(refresh.access_token),
                "avatar": avatar_data,
                "user": UserDetailSerializer(user, context={"request": request}).data,
                "message": "Login successful",
            },
            status=200,
        )

    def verify_apple_token(self, identity_token):
        # Fetch Apple public keys
        jwks_url = "https://appleid.apple.com/auth/keys"
        jwks = requests.get(jwks_url).json()

        header = jwt.get_unverified_header(identity_token)
        kid = header["kid"]

        # Find matching public key
        key = next((k for k in jwks["keys"] if k["kid"] == kid), None)
        if not key:
            raise ValueError("Public key not found for kid")

        public_key = RSAAlgorithm.from_jwk(key)

        # Decode & verify
        payload = jwt.decode(
            identity_token,
            public_key,
            algorithms=["RS256"],
            audience=settings.APPLE_CLIENT_ID,
            issuer="https://appleid.apple.com",
        )
        return payload


class MixedTokenRefreshView(TokenViewBase):
    """
    Handles refresh for both normal users and guest users.
    """
    serializer_class = MixedTokenRefreshSerializer

class SessionView(APIView):
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def get(self, request):
        activity_logger.info("Session fetch attempt.")
        user = request.user

        # ✅ Lazily ensure settings exist (for both GuestUser and User)
        from .utils import ensure_user_setting_for
        from .utils import settings_to_dict
        try:
            setting = ensure_user_setting_for(user)
            settings_payload = settings_to_dict(setting)
        except Exception as e:
            activity_logger.exception("Failed to ensure settings in session: %s", e)
            # Fallback (don’t break session fetch)
            settings_payload = {
                "free_public_avatars": False,
                "free_message_count": 0,
            }

        if isinstance(user, GuestUser):
            guest_data = {
                "id": str(user.id),
                "email": None,
                "full_name": "Guest User",
                "date_joined": None,
                "profile_image": None,
                "tokens": 0,
                "total_tokens": 0,
                "user_type": "guest",
                "isUserSubscribeOnce": False,
                "isCurrentlyEnabledSubscription": False,
                "is_ad_free": False,
                # include settings
                **settings_payload,
            }
            return Response({"user": guest_data, "message": messages.GUEST_SESSION_FETCH_SUCCESS})

        # Registered user
        serializer = UserLoginSerializer(user, context={"request": request})
        activity_logger.info("Session fetched successfully for user: %s", user.id)
        return Response({
            "user": serializer.data,
            "message": messages.SESSION_FETCH_SUCCESS,
        })
    

class UserReportIssueCreateView(generics.CreateAPIView):
    queryset = UserReportIssue.objects.all()
    serializer_class = UserReportIssueSerializer
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def perform_create(self, serializer):
        user = self.request.user

        if isinstance(user, User):
            serializer.save(user=user)
        elif isinstance(user, GuestUser):
            serializer.save(guest_user=user)
        else:
            raise ValueError("Invalid authentication: not User or GuestUser")
        
    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        return Response(
            {
                "message": messages.USER_REPORT_ISSUE_SUCCESS,
                **response.data,
            },
            status=response.status_code,
        )
    

class UserSettingView(APIView):
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def get(self, request, *args, **kwargs):
        activity_logger.info("Fetching user settings.")
        user = request.user

        defaults = {
            "free_public_avatars": True,
            "free_message_count": 10,
        }

        if isinstance(user, GuestUser):
            setting = UserSetting.objects.all_with_deleted().filter(guest_user=user).first()
        elif isinstance(user, User):
            setting = UserSetting.objects.all_with_deleted().filter(user=user).first()
        else:
            activity_logger.error("Invalid user type for settings fetch.")
            return Response(
                {"detail": "Invalid user type."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if setting:
            if setting.deleted_at:
                # 🔥 Restore and reset defaults
                setting.deleted_at = None
                setting.deleted_by = None
                setting.is_active = True
                setting.free_public_avatars = defaults["free_public_avatars"]
                setting.free_message_count = defaults["free_message_count"]
                setting.save(update_fields=["deleted_at", "deleted_by", "is_active", "free_public_avatars", "free_message_count"])
                activity_logger.info("Soft-deleted UserSetting restored for user: %s", user.id if hasattr(user, "id") else "guest")
        else:
            # 🔥 Create new
            if isinstance(user, GuestUser):
                setting = UserSetting.objects.create(guest_user=user, **defaults)
            else:
                setting = UserSetting.objects.create(user=user, **defaults)
            activity_logger.info("New UserSetting created for user: %s", user.id if hasattr(user, "id") else "guest")

        data = {
            "free_public_avatars": setting.free_public_avatars,
            "free_message_count": setting.free_message_count,
        }
        activity_logger.info("User settings fetched successfully.")
        return Response(
            {
                "message": messages.USER_SETTING_FETCH_SUCCESS,
                **data,
            },
            status=status.HTTP_200_OK,
        )

    

class IncrementSubscriptionVisitView(APIView):
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def post(self, request, *args, **kwargs):
        user = request.user  

        # Works for both GuestUser and User
        user.subscription_page_visits = (user.subscription_page_visits or 0) + 1
        user.save(update_fields=["subscription_page_visits"])

        return Response(
            {
                "message": "Visit counted",
                "user_id": user.id,
                "visits": user.subscription_page_visits,
            },
            status=status.HTTP_200_OK,
        )

    

class UserEventCreateView(generics.CreateAPIView):
    serializer_class = UserEventSerializer
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def perform_create(self, serializer):
        if isinstance(self.request.user, GuestUser):
            serializer.save(guest_user=self.request.user)
        else:
            serializer.save(user=self.request.user)
