from django.utils.translation import gettext_lazy as _

# =====================================================================================
# GENERAL & AUTHENTICATION MESSAGES
# =====================================================================================

EMAIL_REQUIRED = _("Please enter your email address.")
GOOGLE_ACCOUNT_ID_REQUIRED = _("Please provide your Google account ID.")
SUPERUSER_STAFF_STATUS_REQUIRED = _("A superuser must also be marked as staff.")
SUPERUSER_STATUS_REQUIRED = _("A superuser must also be marked as superuser.")
AUTHENTICATION_REQUIRED = _("You need to log in to continue.")
AUTHENTICATION_FAILED = _("Login failed. Please check your email and password.")
METHOD_NOT_ALLOWED = _("This action is not permitted. Please check your permissions or try a different approach.")
UNAUTHORIZED = _("You are not authorized to access this.")
UNEXPECTED_SERVER_ERROR = _("An unexpected error occurred. Please try again later.")
INVALID_JSON = _("The data format is invalid.")
INVALID_DATA_FORMAT = _("The information you submitted is in an incorrect format.")
UNAUTHORIZED_APP_SOURCE = _("This app source is not authorized.")


# =====================================================================================
# USER ACCOUNT & PROFILE
# =====================================================================================

USER_CREATION_SUCCESS = _("Account created successfully.")
PROFILE_FETCH_SUCCESS = _("Profile loaded successfully.")
PROFILE_UPDATE_SUCCESS = _("Profile updated successfully.")
ACCOUNT_DELETE_SUCCESS = _("Account deleted successfully.")
ACCOUNT_DELETE_FAILED = _("Unable to delete account at this time. Please try again later.")
USER_REPORT_ISSUE_SUCCESS = _("Issue reported successfully. Thank you for your feedback.")
USER_SETTING_FETCH_SUCCESS = _("Settings loaded successfully.")


# =====================================================================================
# PASSWORD MANAGEMENT
# =====================================================================================

PASSWORD_CHANGED_SUCCESS = _("Password changed successfully.")
PASSWORD_RESET_EMAIL_SENT = _("If the email is registered, a password reset link has been sent.")
PASSWORD_RESET_SUCCESS = _("Password reset successfully.")
OLD_PASSWORD_REQUIRED = _("Please enter your current password.")
OLD_PASSWORD_BLANK = _("Current password cannot be blank.")
NEW_PASSWORD_REQUIRED = _("Please enter a new password.")
NEW_PASSWORD_BLANK = _("New password cannot be blank.")
CONFIRM_NEW_PASSWORD_REQUIRED = _("Please confirm your new password.")
CONFIRM_NEW_PASSWORD_BLANK = _("Password confirmation cannot be blank.")
WRONG_OLD_PASSWORD = _("The current password you entered is incorrect.")
PASSWORDS_DO_NOT_MATCH = _("Passwords do not match. Please try again.")
NEW_PASSWORD_SAME_AS_OLD = _("New password cannot be the same as the current one.")
NEW_PASSWORD_MUST_DIFFER = _("Please choose a password different from your current one.")
INVALID_OR_EXPIRED_TOKEN = _("The link is invalid or has expired. Please request a new one.")


# =====================================================================================
# SOCIAL AUTHENTICATION (SSO)
# =====================================================================================

LOGIN_SUCCESS = _("Logged in successfully.")
SSO_INVALID_GOOGLE_TOKEN = _("Invalid Google sign-in token. Please try again.")
GOOGLE_REDIRECT_URL_GENERATED = _("Redirecting to Google for sign-in...")
GOOGLE_AUTH_CODE_NOT_FOUND = _("Google authorization code not found. Please try again.")
GOOGLE_TOKEN_EXCHANGE_FAILED = _("Failed to connect to Google. Please try again.")
GOOGLE_INVALID_TOKEN = _("Google token is invalid. Please sign in again.")
SSO_GOOGLE_TOKEN_MISSING_EMAIL_CLAIM = _("Google sign-in did not return an email address.")
FACEBOOK_REDIRECT_URL_GENERATED = _("Redirecting to Facebook for sign-in...")
FACEBOOK_AUTH_CODE_NOT_FOUND = _("Facebook authorization code not found. Please try again.")
FACEBOOK_TOKEN_EXCHANGE_FAILED = _("Failed to connect to Facebook. Please try again.")
FACEBOOK_EMAIL_NOT_FOUND = _("Unable to retrieve email from Facebook. Please check permissions.")
SSO_INVALID_FACEBOOK_TOKEN = _("Invalid Facebook sign-in token. Please try again.")
SSO_FACEBOOK_TOKEN_MISSING_EMAIL_CLAIM = _("Facebook sign-in did not return an email address.")


# =====================================================================================
# AVATAR & PERSONA
# =====================================================================================

CATEGORIES_RETRIVAL_SUCCESS = _("Categories loaded successfully.")
AVATAR_CREATION_SUCCESS = _("Avatar created successfully.")
AVATAR_CLAIM_SUCCESS = _("Avatar claimed successfully.")
AVATAR_LIST_SUCCESS = _("Avatars loaded successfully.")
AVATAR_RETRIEVE_SUCCESS = _("Avatar details loaded successfully.")
DRAFT_TOKEN_REQUIRED = _("Draft token is required.")
INVALID_OR_ALREADY_CLAIMED_TOKEN = _("Token is invalid or has already been used.")
AVATAR_NOT_FOUND = _("Avatar not found.")
FAILED_TO_BUILD_PERSONA_PROMPT = _("Unable to generate persona details. Please try again.")
AVATAR_PERMISSION_DENIED = _("You do not have permission to access this avatar.")
AVATAR_LIKED_SUCCESS = _("Avatar liked successfully.")
AVATAR_TRENDING_SUCCESS = _("Trending avatars retrieved successfully.")
AVATAR_ALREADY_LIKED = _("You have already liked this avatar.")


# =====================================================================================
# IMAGE GENERATION
# =====================================================================================

AVATAR_GENERATION_PERMISSION_DENIED = _("You do not have permission to generate images for this avatar.")
PHOTO_ID_REQUIRED = _("Photo ID is required.")
PHOTO_NOT_FOUND = _("Photo not found or unavailable.")
PHOTO_GENERATION_PLACEHOLDER_ONLY = _("Images can only be generated from placeholder photos.")
MAX_PHOTOS_EXCEEDED = _("Maximum of 6 photos allowed per avatar.")
NO_PLACEHOLDER_PHOTOS = _("No placeholder photos available for generation.")
STATUS_RETRIEVED_SUCCESS = _("Status loaded successfully.")
IMAGE_GENERATION_FAILED = _("Image generation failed. Please try again.")


# =====================================================================================
# CHAT & MESSAGING
# =====================================================================================

CHAT_FETCH_SUCCESS = _("Chats loaded successfully.")
CHAT_CREATE_SUCCESS = _("Chat created successfully.")
CHAT_DELETE_SUCCESS = _("Chat deleted successfully.")
MESSAGE_FETCH_SUCCESS = _("Messages loaded successfully.")
MESSAGE_CREATE_SUCCESS = _("Message sent successfully.")
ATTACHMENT_UPLOAD_SUCCESS = _("Attachment uploaded successfully.")
CHAT_ALREADY_EXISTS = _("A chat with this avatar already exists.")


# =====================================================================================
# REAL-TIME SESSIONS & VOICE CALLS
# =====================================================================================

SESSION_FETCH_SUCCESS = _("Session loaded successfully.")
OPENAI_SESSION_ERRORS = _("There was an error with the voice session.")
NO_CLIENT_SECRET_RETURNED_FROM_OPENAI = _("No session details returned from the service.")
NETWORK_ERROR_CONTACTING_OPENAI = _("Network error while connecting to the voice service.")
TURN_NOT_CONFIGURED_ON_SERVER = _("Voice server is not configured.")
MISSING_SDP_TYPE = _("Session details are missing.")
VOICE_CALL_ENABLE_FOR_SPECIFIC_USERS = _("Voice calls are not yet available for your account.")
OPENAI_CONFIG_ERROR = _("Voice service configuration error.")
INVALID_INPUT_AUDIO_NOISE_REDUCTION = _("Invalid audio settings provided.")
BROWSER_OPENAI_CONNECT_FAILED = _("Failed to connect to the voice service from your browser.")
INSUFFICIENT_TOKENS_TO_START_CALL = _("Not enough tokens to start a voice call.")
OPENAI_CONNECT_FAILED = _("Failed to connect to the voice service.")




# =====================================================================================
# SUBSCRIPTIONS & TRANSACTIONS
# =====================================================================================

FREE_AVATAR_LIMIT_REACHED = _("Free avatar limit reached. Subscribe to create more.")
SUBSCRIPTION_CREATE_SUCCESS = _("Subscription created successfully.")
SUBSCRIPTION_ALREADY_ACTIVE = _("You already have an active subscription.")
SUBSCRIPTION_CANCEL_SUCCESS = _("Subscription canceled successfully.")
SUBSCRIPTION_NOT_FOUND = _("Subscription not found.")
SUBSCRIPTION_PAYLOAD_MUST_BE_DICT_OR_JSON = _("Subscription payload must be a dictionary or JSON object.")
ONE_TIME_PURCHASE_SUCCESS = _("Purchase completed successfully.")
NO_ACTIVE_SUBSCRIPTION = _("No active subscription found.")
INVALID_JSON_IN_SUBSCRIPTION_PAYLOAD = _("Invalid JSON in subscription payload.")
GOOGLE_VERIFICATION_FAILED = _("Failed to verify Google subscription purchase.")
APPLE_VERIFICATION_FAILED = _("Failed to verify Apple subscription purchase.")
ONE_TIME_PURCHASE_SUCCESS = "Purchase successful! Tokens credited 🎉"
ONE_TIME_PURCHASE_EXISTS = "This purchase already exists for your account."
ONE_TIME_ADFREE_SUCCESS = "Ad-free purchase successful! Enjoy an uninterrupted experience 🎉"
ONE_TIME_ADFREE_FAILED = "Ad-free purchase failed. Please try again."



# =====================================================================================
# WEBHOOKS
# =====================================================================================

GOOGLE_WEBHOOK_RECEIVED = _("Google notification received.")
APPLE_WEBHOOK_RECEIVED = _("Apple notification received.")
WEBHOOK_EMPTY_REQUEST = _("No data received.")
WEBHOOK_NO_DATA = _("No data available.")
WEBHOOK_MISSING_PURCHASE_TOKEN_OR_SUBSCRIPTION_ID = _("Missing purchase_token or subscription_id")

# =====================================================================================
# GUEST USER
# =====================================================================================

GUEST_LOGIN_SUCCESS = _("Logged in as guest.")
GUEST_LOGIN_EXISTING = _("Welcome back, guest.")
GUEST_AVATAR_LIMIT_REACHED = _("Guests can create only 1 free avatar. Sign up for more.")
GUEST_CANNOT_LIKE = _("Guests cannot like avatars. Sign up to use this feature.")
GUEST_USER_AVATAR_LIMIT_REACHED = _("Guest limit reached: only 1 free avatar allowed. Please sign up.")
GUEST_SESSION_FETCH_SUCCESS = _("Guest session loaded successfully.")


# =====================================================================================
# LOGOUT
# =====================================================================================

LOGOUT_SUCCESS = _("Logged out successfully.")
LOGOUT_FAILED = _("Logout failed. The token may be invalid.")
LOGOUT_MISSING_TOKEN = _("Refresh token is required for logout.")


