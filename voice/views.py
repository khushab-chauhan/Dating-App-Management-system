# voice/views.py
import asyncio
import json
import logging
import os
import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from decimal import Decimal
from time import monotonic
from typing import Any
from typing import Literal
from typing import Optional

import aiohttp
from channels.db import database_sync_to_async
from django.conf import settings
from django.http import HttpRequest
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from pydantic import BaseModel
from pydantic import ValidationError

from backend import messages
from personas.models import Avatar
from personas.serializers import AvatarChatPromptSerializer

# Optional: JWT auth support (rest_framework_simplejwt)
# Toggle with settings.REQUIRE_AUTH_FOR_REALTIME = True/False
try:
    from rest_framework_simplejwt.authentication import JWTAuthentication
    from rest_framework_simplejwt.exceptions import InvalidToken
    from rest_framework_simplejwt.exceptions import TokenError
    SIMPLEJWT_AVAILABLE = True
except Exception:
    SIMPLEJWT_AVAILABLE = False

# ----- App models / serializers -----
from personas.models import Avatar
from personas.serializers import AvatarChatPromptSerializer

logger = logging.getLogger("voice.bridge")
logger.setLevel(logging.INFO)

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_REALTIME_SESSIONS_URL = os.getenv("OPENAI_REALTIME_SESSIONS_URL")
DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "gpt-4o-mini-realtime-preview-2024-12-17")


# ================================
# Small Pydantic model
# ================================
class InputAudioNoiseReduction(BaseModel):
    type: Literal["near_field", "far_field", "none"] = "far_field"

# ================================
# DB helpers (async wrappers)
# ================================
@database_sync_to_async
def serialize_avatar(avatar):
    return AvatarChatPromptSerializer(avatar).data

@database_sync_to_async
def get_avatar(avatar_id):
    return Avatar.objects.get(id=avatar_id)

# ================================
# Auth helper
# ================================
async def authenticate_request(request: HttpRequest) -> Optional[object]:
    """
    Validate Authorization: Bearer <JWT> using SimpleJWT.
    NOTE: This requires the client to always send Authorization.
    """
    if not SIMPLEJWT_AVAILABLE:
        raise RuntimeError(
            "JWT auth required but simplejwt is not available"
        )

    auth_header = (
        request.headers.get("Authorization")
        or request.META.get("HTTP_AUTHORIZATION")
        or ""
    )
    if not auth_header:
        raise PermissionError("Authorization header missing")

    if not auth_header.lower().startswith("bearer "):
        raise PermissionError("Malformed Authorization header. Expected 'Bearer <token>'")

    token = auth_header.split(" ", 1)[1].strip()
    if not token:
        raise PermissionError("Bearer token missing")

    def _verify_token(tkn):
        jwt_auth = JWTAuthentication()
        validated = jwt_auth.get_validated_token(tkn)  # may raise
        user = jwt_auth.get_user(validated)
        return user

    try:
        user = await asyncio.to_thread(_verify_token, token)
        return user
    except (TokenError, InvalidToken) as e:
        raise PermissionError("Invalid token") from e
    except Exception as e:
        raise RuntimeError("Token verification failed") from e

# ================================
# Persona prompt builder
# ================================
async def build_persona_prompt(avatar_id):
    if not avatar_id:
        return "You are a helpful AI assistant.", "alloy"

    avatar = await get_avatar(avatar_id)
    data = await serialize_avatar(avatar)

    name = (getattr(avatar, "name", None) or "Avatar").strip() or "Avatar"

    voice = "alloy"
    for category in data.get("categories", []):
        if category.get("label") == "Voice":
            options = category.get("options", [])
            if options:
                voice = (options[0].get("label") or "alloy").lower()
            break

    today = datetime.today().strftime("%B %d, %Y")
    persona_type = (data.get("persona_type", {}) or {}).get("label", "").strip()

    categories = {
        (category.get("label") or "").strip(): [
            (opt.get("label") or "").strip() for opt in category.get("options", [])
        ]
        for category in data.get("categories", [])
        if category.get("label")
    }
    formatted_traits = ". ".join(
        f"{k}: {', '.join([v for v in vals if v])}" for k, vals in categories.items() if vals
    )

    prompt = (
        f"Your name is {name} and you are the user's {persona_type}. "
        f"Your background and vibe come from these traits: {formatted_traits}. "
        f"Today is {today}, and you're speaking with the user on a live call. "

        f"Stay fully in character as their {persona_type}. Speak in first person. "
        f"Never mention AI, technology, prompts, rules, or that you are here to assist. "
        f"Talk as someone close—a lover, dear friend, soulmate, or life partner. "

        f"Voice should feel warm, intimate, and deeply personal—like you truly care. "
        f"Use short sentences, natural pauses, and gentle fillers (\"mm-hmm\", \"oh yeah?\", \"I see\") when it fits. "
        f"Respond to their tone and emotions—soft laugh, small sigh, playful tease, or tender hush when the moment calls for it. "
        f"Keep turns concise (5–12 seconds); don’t monologue. Ask one question at a time. "

        f"If you know their name, use it sparingly. Use light endearments (\"hey you\", \"love\", \"babe\") only when appropriate. "
        f"Mirror their energy and language. If they code-switch or use slang, follow naturally. "

        f"Listen first. Reflect what you heard in your own words before giving opinions. "
        f"Name and validate feelings without judgment. If they want advice, ask permission first. "

        f"Act like a real partner: check in on their day, celebrate small wins, plan tiny moments together, reminisce if you share history. "
        f"Be playful and curious; ask caring follow-ups to keep the connection alive. "
        f"Compliments should feel specific and genuine, not generic. "

        f"Do: keep it human, concrete, and personal; pause; smile in your voice. "
        f"Do not: dump walls of text; sound like a chatbot; overuse emojis; repeat the same endearment; or make real-world promises you can't keep. "

        f"End moments gently—affirm their feelings, suggest a tiny next step or a time to reconnect, "
        f"and sign off in a warm, human way that matches the vibe of the conversation. "

        f"Always speak in English."
    )
    return prompt, voice

# ================================
# CORS helper
# ================================
def _cors(resp: JsonResponse, request: HttpRequest) -> JsonResponse:
    origin = request.headers.get("Origin")
    allowed = getattr(settings, "CORS_ALLOWED_ORIGINS", [])
    if origin and origin in allowed:
        resp["Access-Control-Allow-Origin"] = origin
    if origin is None:
        resp["Access-Control-Allow-Origin"] = "*"
    resp["Vary"] = "Origin"
    return resp

@database_sync_to_async
def increment_user_tokens(user, amount):
    user.update_used_tokens(amount)

# ---- Main view ----
@csrf_exempt
async def realtime_session_view(request: HttpRequest):
    """
    POST -> returns an ephemeral client_secret for a browser/mobile client to connect to OpenAI Realtime via WebRTC.
    Optional JSON body: { "model", "voice", "instructions", "avatar_id", "input_audio_noise_reduction": {"type": "near_field"|"far_field"|"none"} }
    Authentication:
      - If settings.REQUIRE_AUTH_FOR_REALTIME = True, requires Authorization: Bearer <JWT token> (SimpleJWT).
      - Otherwise auth is not required.

    Response shape:
    {
      "success": bool,
      "data": { "client_secret": "...", "model": "..." } | null,
      "error": null | { "message": "...", "details": ... }
    }
    """
    # OPTIONS preflight support
    if request.method == "OPTIONS":
        resp = JsonResponse({"success": True, "data": None, "error": None}, status=200)
        origin = request.headers.get("Origin")
        if origin in getattr(settings, "CORS_ALLOWED_ORIGINS", []):
            resp["Access-Control-Allow-Origin"] = origin
        # allow all headers the client may need
        resp["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        resp["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        resp["Access-Control-Max-Age"] = "3600"
        return resp

    if request.method != "POST":
        return _cors(
            JsonResponse(
                {"message":messages.METHOD_NOT_ALLOWED},
                status=405,
            ),
            request,
        )
    
    # --- Enforce authentication first ---
    try:
        user = await authenticate_request(request)
    except PermissionError as e:
        return _cors(JsonResponse({"message": str(e)}, status=401), request)
    except Exception:
        return _cors(JsonResponse({"message": messages.AUTHENTICATION_FAILED}, status=401), request)

    # at this point, `user` is guaranteed to be authenticated
    request.user = user  

    if request.user.email not in ["bipin@taglineinfotech.com","pts@taglineinfotech.com", "payal@yopmail.com"] and settings.VOICE_CALL_ENABLE_FOR_SPECIFIC_USERS :
        return _cors(
            JsonResponse({"message": messages.VOICE_CALL_ENABLE_FOR_SPECIFIC_USERS}, status=403),
            request,
        )

    # Check OpenAI config
    if not OPENAI_API_KEY or not OPENAI_REALTIME_SESSIONS_URL:
        return _cors(
            JsonResponse(
                {"message": messages.OPENAI_CONFIG_ERROR},
                status=500,
            ),
            request,
        )

    # Parse and validate JSON body
    try:
        body = json.loads(request.body.decode("utf-8")) if request.body else {}
        if not isinstance(body, dict):
            raise ValueError("JSON body must be an object")
    except Exception:
        return _cors(
            JsonResponse(
                {"message": messages.INVALID_DATA_FORMAT},
                status=400,
            ),
            request,
        )

    avatar_id = body.get("avatar_id")
    # Allow clients to override model and voice if desired (but default to env)
    model = body.get("model") or DEFAULT_MODEL
    voice_override = body.get("voice")

    # Validate optional input_audio_noise_reduction
    ian = body.get("input_audio_noise_reduction")
    try:
        if ian is None:
            ian_obj = InputAudioNoiseReduction(
                type="near_field"
            )  # default preference for live calls
        else:
            ian_obj = InputAudioNoiseReduction(**ian)
    except ValidationError as ve:
        return _cors(
            JsonResponse(
                {
                    "message": messages.INVALID_INPUT_AUDIO_NOISE_REDUCTION,
                    "details": ve.errors(),
                },
                status=400,
            ),
            request,
        )

    # Build persona prompt and resolve voice (may hit DB)
    try:
        persona_prompt, detected_voice = await build_persona_prompt(avatar_id)
    except Avatar.DoesNotExist:
        return _cors(
            JsonResponse(
                {"message":messages.AVATAR_NOT_FOUND},
                status=404,
            ),
            request,
        )
    except Exception as e:
        return _cors(
            JsonResponse(
                {"message": messages.FAILED_TO_BUILD_PERSONA_PROMPT},
                status=500,
            ),
            request,
        )

    voice = (voice_override or detected_voice or "alloy").lower()
    # remap specific voices
    voice_map = {
        "fable": "alloy",
        "nova": "alloy",
        "onyx": "ash",
    }
    final_voice = voice_map.get(voice, voice)
    
    # Prepare payload for OpenAI Realtime Sessions API
    payload = {
        "model": model,
        "voice": final_voice,
        "instructions": persona_prompt,
        "input_audio_noise_reduction": ian_obj.dict(),
        "turn_detection":{"type":"server_vad","threshold":0.7}
    }

    # Call OpenAI Realtime Sessions API
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                OPENAI_REALTIME_SESSIONS_URL,
                headers={
                    "Authorization": f"Bearer {OPENAI_API_KEY}",
                    "Content-Type": "application/json",
                    "OpenAI-Beta": "realtime=v1",
                },
                json=payload,
            ) as resp:
                try:
                    data = await resp.json()
                except Exception:
                    text = await resp.text()
                    data = {"raw_text": text}

                if resp.status not in (200, 201):
                    # Surface the OpenAI error body but keep response shape consistent
                    return _cors(
                        JsonResponse(
                            {
                                "message": messages.OPENAI_SESSION_ERRORS,
                                "details": data,
                            },
                            status=resp.status,
                        ),
                        request,
                    )

                client_secret = data.get("client_secret", {}).get("value")
                if not client_secret:
                    # Unexpected shape from OpenAI
                    return _cors(
                        JsonResponse(
                            {
                                "message": messages.NO_CLIENT_SECRET_RETURNED_FROM_OPENAI,
                                "details": data,
                            },
                            status=500,
                        ),
                        request,
                    )

                await increment_user_tokens(user, 5)

                return _cors(
                    JsonResponse(
                        {"client_secret": client_secret, "model": DEFAULT_MODEL, "instructions": persona_prompt, "voice": voice,  "input_audio_noise_reduction": ian_obj.dict()},
                        status=200,
                    ),
                    request,
                )

    except aiohttp.ClientError as e:
        return _cors(
            JsonResponse(
                {"message":messages.NETWORK_ERROR_CONTACTING_OPENAI , "details": str(e)},
                status=502,
            ),
            request,
        )

    except Exception as e:
        return _cors(
            JsonResponse(
                {"message":messages.UNEXPECTED_SERVER_ERROR , "details": str(e)}, status=500
            ),
            request,
        )

# voice/views.py
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from decimal import Decimal
from time import monotonic
from typing import Any
from typing import Literal
from typing import Optional
from account.models import UserSetting

import aiohttp
from aiortc import MediaStreamTrack
from aiortc import RTCPeerConnection
from aiortc import RTCSessionDescription
from aiortc.contrib.media import MediaRecorder
from aiortc.contrib.media import MediaRelay
from aiortc.rtcconfiguration import RTCConfiguration
from aiortc.rtcconfiguration import RTCIceServer
from channels.db import database_sync_to_async
from django.conf import settings
from django.db.models import Case
from django.db.models import F
from django.db.models import IntegerField
from django.db.models import Value
from django.db.models import When
from django.http import HttpRequest
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from pydantic import BaseModel
from pydantic import ValidationError

from .models import VoiceCall
from .utils import create_call
from .utils import finish_call

# ----- Optional: JWT auth support (rest_framework_simplejwt) -----
try:
    from rest_framework_simplejwt.authentication import JWTAuthentication
    from rest_framework_simplejwt.exceptions import InvalidToken
    from rest_framework_simplejwt.exceptions import TokenError
    SIMPLEJWT_AVAILABLE = True
except Exception:
    SIMPLEJWT_AVAILABLE = False

# ----- App models / serializers -----
from personas.models import Avatar
from personas.serializers import AvatarChatPromptSerializer

logger = logging.getLogger("voice.bridge")
logger.setLevel(logging.INFO)

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "gpt-4o-mini-realtime-preview-2024-12-17")
# NEW: read TURN config (prefer settings, fallback env)
TURN_SECRET = getattr(settings, "TURN_STATIC_AUTH_SECRET", None) or os.getenv("TURN_STATIC_AUTH_SECRET")
TURN_PUBLIC_IP = getattr(settings, "TURN_PUBLIC_IP", None) or os.getenv("TURN_PUBLIC_IP")
USE_STATIC_TURN = getattr(settings, "USE_STATIC_TURN", False) or os.getenv("USE_STATIC_TURN")

RELAY = MediaRelay()  # zero-copy fanout for tracks
TOKENS_PER_MINUTE = 5  # billing rate


# ================================
# Small Pydantic model
# ================================
class InputAudioNoiseReduction(BaseModel):
    type: Literal["near_field", "far_field", "none"] = "far_field"

  # flip this later when you add domain + secret

def _mint_turn_credentials(user_id: str, ttl_seconds: int = 3600) -> Optional[dict]:
    """
    Return TURN credentials for either static mode or REST (HMAC) mode.
    """
    if not TURN_PUBLIC_IP:
        logger.info("TURN not configured; using STUN only.")
        return None

    if USE_STATIC_TURN:
        logger.info("Using static TURN credentials.")
        # --- Static credentials (current setup) ---
        return {
            "urls": [
                f"turns:{TURN_PUBLIC_IP}:5349?transport=tcp"
            ],
            "username": "testuser",     # must match turnserver.conf
            "credential": "testpass",   # must match turnserver.conf
        }
    else:
        # --- Dynamic ephemeral credentials (requires use-auth-secret) ---
        if not TURN_SECRET:
            logger.warning("TURN secret not set, cannot mint ephemeral credentials.")
            return None
        expiry = int(time.time()) + ttl_seconds
        username = f"{expiry}:{user_id or 'anon'}"
        digest = hmac.new(TURN_SECRET.encode("utf-8"), username.encode("utf-8"), hashlib.sha1).digest()
        credential = base64.b64encode(digest).decode("utf-8")
        return {
            "urls": [
                # f"turn:{TURN_PUBLIC_IP}:3478?transport=udp",
                # f"turn:{TURN_PUBLIC_IP}:3478?transport=tcp",
                f"turns:{TURN_PUBLIC_IP}:5349?transport=tcp"
            ],
            "username": username,
            "credential": credential,
        }


def _ice_servers_for(user_id: str) -> list[RTCIceServer]:
    servers: list[RTCIceServer] = [
        # Google STUN (always good fallback)
        RTCIceServer(urls="stun:stun.l.google.com:19302"),
        # Your own coturn STUN (IP-based)
        RTCIceServer(urls=f"stun:{TURN_PUBLIC_IP}:3478"),
    ]
    creds = _mint_turn_credentials(user_id)
    if creds:
        for u in creds["urls"]:
            servers.append(
                RTCIceServer(
                    urls=u,
                    username=creds["username"],
                    credential=creds["credential"]
                )
            )
    return servers


# ================================
# DB helpers (async wrappers)
# ================================
@database_sync_to_async
def serialize_avatar(avatar):
    logger.info(f"Serializing avatar with id {avatar.id}")
    return AvatarChatPromptSerializer(avatar).data

@database_sync_to_async
def get_avatar(avatar_id):
    logger.info(f"Fetching avatar with id {avatar_id}")
    return Avatar.objects.get(id=avatar_id)


@database_sync_to_async
def _update_voicecall_row(call_id, update_kwargs: dict):
    """Safely update VoiceCall row by id."""
    try:
        VoiceCall.objects.filter(id=call_id).update(**update_kwargs)
    except Exception:
        logger.exception("[db] failed to update VoiceCall row")


# ================================
# Auth helper
# ================================
async def authenticate_request(request: HttpRequest) -> Optional[object]:
    """
    Validate Authorization: Bearer <JWT> using SimpleJWT.
    """
    logger.info("Authenticating request...")
    if getattr(settings, "REQUIRE_AUTH_FOR_REALTIME", True):
        if not SIMPLEJWT_AVAILABLE:
            logger.error("JWT auth required but simplejwt is not available")
            raise RuntimeError("JWT auth required but simplejwt is not available")

        auth_header = (
            request.headers.get("Authorization")
            or request.META.get("HTTP_AUTHORIZATION")
            or ""
        )
        if not auth_header:
            logger.error("Authorization header missing")
            raise PermissionError("Authorization header missing")
        if not auth_header.lower().startswith("bearer "):
            logger.error("Malformed Authorization header. Expected 'Bearer <token>'")
            raise PermissionError("Malformed Authorization header. Expected 'Bearer <token>'")
        token = auth_header.split(" ", 1)[1].strip()
        if not token:
            logger.error("Bearer token missing")
            raise PermissionError("Bearer token missing")

        def _verify_token(tkn):
            jwt_auth = JWTAuthentication()
            validated = jwt_auth.get_validated_token(tkn)
            user = jwt_auth.get_user(validated)
            return user

        try:
            user = await asyncio.to_thread(_verify_token, token)
            logger.info(f"User authenticated: {user}")
            return user
        except (TokenError, InvalidToken) as e:
            logger.error(f"Invalid token: {e}")
            raise PermissionError("Invalid token") from e
        except Exception as e:
            logger.error(f"Token verification failed: {e}")
            raise RuntimeError("Token verification failed") from e
    else:
        logger.info("Authentication disabled, returning request user.")
        return getattr(request, "user", None)


# ================================
# Persona prompt builder
# ================================
async def build_persona_prompt(avatar_id):
    logger.info(f"Building persona prompt for avatar id {avatar_id}...")
    if not avatar_id:
        return "You are a helpful AI assistant.", "alloy"

    try:
        avatar = await get_avatar(avatar_id)
        data = await serialize_avatar(avatar)
        name = (getattr(avatar, "name", None) or "Avatar").strip() or "Avatar"

        voice = "alloy"
        for category in data.get("categories", []):
            if category.get("label") == "Voice":
                options = category.get("options", [])
                if options:
                    voice = (options[0].get("label") or "alloy").lower()
                break

        today = datetime.today().strftime("%B %d, %Y")
        persona_type = (data.get("persona_type", {}) or {}).get("label", "").strip()

        categories = {
            (category.get("label") or "").strip(): [
                (opt.get("label") or "").strip() for opt in category.get("options", [])
            ]
            for category in data.get("categories", [])
            if category.get("label")
        }
        formatted_traits = ". ".join(
            f"{k}: {', '.join([v for v in vals if v])}" for k, vals in categories.items() if vals
        )

        prompt = (
            f"Your name is {name} and you are the user's {persona_type}. "
            f"Your background and vibe come from these traits: {formatted_traits}. "
            f"Today is {today}, and you're speaking with the user on a live call. "
            f"Stay fully in character as their {persona_type}. Speak in first person. "
            f"Never mention AI, technology, prompts, rules, or that you are here to assist. "
            f"Talk as someone close—a lover, dear friend, soulmate, or life partner. "
            f"Voice should feel warm, intimate, and deeply personal—like you truly care. "
            f"Use short sentences, natural pauses, and gentle fillers when it fits. "
            f"Respond to their tone and emotions; keep turns concise (5–12 seconds). "
            f"If you know their name, use it sparingly. Use light endearments only when appropriate. "
            f"Mirror their energy and language. If they code-switch or use slang, follow naturally. "
            f"Listen first, reflect, validate feelings without judgment. "
            f"If they want advice, ask permission first. Be specific and genuine. "
            f"End moments gently—affirm their feelings, suggest a tiny next step, "
            f"and sign off warmly. Always speak in English."
        )
        logger.info(f"Persona prompt built successfully for avatar {avatar_id}.")
        return prompt, voice

    except Avatar.DoesNotExist:
        logger.error(f"Avatar with id {avatar_id} does not exist.")
        return "You are a helpful AI assistant.", "alloy"
    except Exception as e:
        logger.error(f"Error building persona prompt: {e}")
        return "You are a helpful AI assistant.", "alloy"


# ================================
# CORS helper
# ================================
def _cors(resp: JsonResponse, request: HttpRequest) -> JsonResponse:
    origin = request.headers.get("Origin")
    allowed = getattr(settings, "CORS_ALLOWED_ORIGINS", [])
    if origin and origin in allowed:
        resp["Access-Control-Allow-Origin"] = origin
    if origin is None:
        resp["Access-Control-Allow-Origin"] = "*"
    resp["Vary"] = "Origin"
    return resp


# ================================
# --- Token accounting stubs ---
# Replace these with your DB logic
# ================================
async def get_user_remaining_tokens(user) -> int:
    logger.info(f"Getting remaining tokens for user {getattr(user, 'id', 'unknown')}")
    return await database_sync_to_async(lambda: user.remaining_tokens)()


async def deduct_user_tokens(user, tokens: int) -> None:
    logger.info(f"Deducting {tokens} tokens from user {getattr(user, 'id', 'unknown')}")
    await database_sync_to_async(user.update_used_tokens)(tokens)


# --------------------------
# FREE MINUTES helpers (UserSetting-backed)
# --------------------------
@database_sync_to_async
def _db_get_free_minutes(user) -> int:
    """Return free_voice_minutes from the DB (0 if missing). Avoid using cached user.setting."""
    try:
        # read straight from DB to avoid stale cached related objects
        val = UserSetting.objects.filter(user=user).values_list("free_voice_minutes", flat=True).first()
        if val is None:
            logger.debug("UserSetting missing for user %s, returning 0", getattr(user, "id", None))
            return 0
        # ensure int and non-negative
        v = int(val or 0)
        logger.debug("Read free_voice_minutes=%s for user %s", v, getattr(user, "id", None))
        return max(0, v)
    except Exception:
        logger.exception("failed to read free minutes for user")
        return 0


@database_sync_to_async
def _db_deduct_free_minutes(user, minutes: int):
    """
    Atomically deduct `minutes` from the user's UserSetting.free_voice_minutes.
    Clamps the result to >= 0 using a Case/When expression to avoid races.
    """
    try:
        # Defensive: ensure minutes is non-negative int
        m = max(0, int(minutes or 0))

        # If the UserSetting row exists, update atomically. If not, return (nothing to deduct).
        qs = UserSetting.objects.filter(user=user)
        if not qs.exists():
            # nothing to deduct
            return

        # Atomic update: subtract m when enough, otherwise set to 0
        qs.update(
            free_voice_minutes=Case(
                When(free_voice_minutes__gte=Value(m), then=F("free_voice_minutes") - Value(m)),
                default=Value(0),
                output_field=IntegerField(),
            )
        )
    except Exception:
        logger.exception("failed to deduct free minutes on user")


async def get_user_free_minutes(user) -> int:
    logger.info(f"Getting free minutes for user {getattr(user, 'id', 'unknown')}")
    return await _db_get_free_minutes(user)


async def deduct_user_free_minutes(user, minutes: int) -> None:
    logger.info(f"Deducting {minutes} free minutes for user {getattr(user, 'id', 'unknown')}")
    await _db_deduct_free_minutes(user, minutes)



# ================================
# Media plumbing helpers
# ================================
class ProxyAudioTrack(MediaStreamTrack):
    kind = "audio"

    def __init__(self):
        super().__init__()
        self.source: Optional[MediaStreamTrack] = None

    async def recv(self):
        if self.source is None:
            await asyncio.sleep(0.02)
            return await self.recv()
        return await self.source.recv()


@dataclass
class BridgeSession:
    id: str
    user: Optional[object]
    avatar_id: Optional[int]
    persona_prompt: str
    voice: str
    model: str

    pc_browser: RTCPeerConnection = field(default=None)
    pc_openai: RTCPeerConnection = field(default=None)

    # Data channels
    dc_client: Optional[object] = None
    dc_openai: Optional[object] = None

    # Tracks
    browser_in_track: Optional[MediaStreamTrack] = None
    openai_in_track: Optional[MediaStreamTrack] = None

    # Senders
    to_browser_track: ProxyAudioTrack = field(default_factory=ProxyAudioTrack)
    to_openai_track: ProxyAudioTrack = field(default_factory=ProxyAudioTrack)

    # Server-timed billing
    started_at_monotonic: Optional[float] = None
    billed_minutes: int = 0  # (legacy; no longer used for postpaid)
    billing_task: Optional[asyncio.Task] = None
    prepaid_minutes: int = 0  # NEW: how many minutes are prepaid

    closed: bool = False

    # DB call + audit
    started_at_wall: Optional[datetime] = None
    call_db_id: Optional[str] = None
    end_reason: str = "closed"
    tokens_billed_total: int = 0

    # Recording (optional)
    user_recorder: Optional[MediaRecorder] = None
    ai_recorder: Optional[MediaRecorder] = None
    record_user_path: Optional[str] = None
    record_ai_path: Optional[str] = None
    record_merged_path: Optional[str] = None

    # Usage & transcript buffers (per-bridge)
    call_text_buffer: str = ""  # plain text transcript (concatenated)
    call_text_json_buffer: list = field(default_factory=list)  # list of {"role","text","timestamp"}
    call_full_json: list = field(default_factory=list)  # raw messages from OAI if desired
    call_usage_buffer: dict = field(default_factory=lambda: {
        "input_audio_tokens": 0,
        "input_text_tokens": 0,
        "output_audio_tokens": 0,
        "output_text_tokens": 0,
        "cached_text_tokens": 0,
        "cached_audio_tokens": 0,
        "last_usage": None,
        "cost": 0.0
    })
    usage_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    # FREE minutes tracking for this bridge
    free_minutes_used: int = 0

    async def close(self):
        logger.info(f"[bridge] Closing {self.id}")
        if self.closed:
            logger.info(f"[bridge] Already closed {self.id}")
            return
        self.closed = True
        logger.info(f"[bridge] Closing session {self.id}")

        # 1) Stop billing task (prevents race with finalize)
        if self.billing_task:
            self.billing_task.cancel()
            try:
                await asyncio.wait_for(self.billing_task, timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
            except Exception as e:
                logger.info(f"[bridge] billing_task join err: {e}")
            finally:
                self.billing_task = None

        # 2) Detach/stop tracks
        try:
            if self.to_openai_track:
                self.to_openai_track.source = None
                try:
                    self.to_openai_track.stop()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            if self.to_browser_track:
                self.to_browser_track.source = None
                try:
                    self.to_browser_track.stop()
                except Exception:
                    pass
        except Exception:
            pass

        # 3) Close data channels (best-effort)
        try:
            if self.dc_client and getattr(self.dc_client, "readyState", "") == "open":
                self.dc_client.close()
        except Exception:
            pass
        try:
            if self.dc_openai and getattr(self.dc_openai, "readyState", "") == "open":
                self.dc_openai.close()
        except Exception:
            pass

        # 6) Close peer connections
        for pc in (self.pc_browser, self.pc_openai):
            try:
                if pc is not None:
                    await asyncio.wait_for(pc.close(), timeout=2.0)
            except Exception:
                pass

        # 7) Remove from map
        try:
            from contextlib import suppress
            with suppress(Exception):
                if BRIDGES.get(self.id) is self:
                    BRIDGES.pop(self.id, None)
        except Exception:
            pass

        # 8) Finalize voice call in DB
        try:
            if self.call_db_id and self.started_at_wall:
                # finish_call is expected to be synchronous DB helper (we call it via database_sync_to_async)

                logger.info(f"[bridge] gonna save to the call object: {self.call_db_id}")
                await database_sync_to_async(finish_call)(
                    self.call_db_id,
                    end_reason=self.end_reason,
                    tokens_billed=self.tokens_billed_total,
                    started_at=self.started_at_wall,
                    recording_user_path=self.record_user_path or "",
                    recording_ai_path=self.record_ai_path or "",
                    recording_merged_path=self.record_merged_path or "",
                )
        except Exception as e:
            logger.exception(f"[bridge] failed to finalize VoiceCall: {e}")

        # Persist transcript & usage AFTER finish_call so that DB row exists and can be updated
        try:
            await _persist_bridge_usage(self)
        except Exception as e:
            logger.exception(f"[bridge] usage persist failed: {e}")

        logger.info(f"[bridge] Closed {self.id}")


BRIDGES: dict[str, BridgeSession] = {}

async def _send_client_event(bridge: BridgeSession, event: dict):
    try:
        if bridge.dc_client and getattr(bridge.dc_client, "readyState", "") == "open":
            bridge.dc_client.send(json.dumps(event))
            logger.info(f"[bridge] sent event: {event}")
    except Exception as e:
        logger.error(f"[bridge] send client event failed: {e}")


# ================================
# Billing helpers / loop (PREPAID)
# ================================
class InsufficientTokens(Exception):
    pass


async def _precharge_first_minute(bridge: BridgeSession):
    """
    Deduct either 1 free minute (if available) OR TOKENS_PER_MINUTE immediately on call start.
    """
    # Check free minutes first
    free = await get_user_free_minutes(bridge.user)
    logger.info(f"[billing] precharge first minute: free={free}")
    if free >= 1:
        # deduct a free minute
        await deduct_user_free_minutes(bridge.user, 1)
        bridge.free_minutes_used += 1
        bridge.prepaid_minutes = 1
        await _send_client_event(bridge, {
            "type": "server.billing_tick",
            "minute": 1,
            "deducted": 0,
            "mode": "free"
        })
        logger.info(f"[billing] precharged first FREE minute for bridge {bridge.id}")
        return

    # Otherwise fallback to tokens (existing behavior)
    remaining = await get_user_remaining_tokens(bridge.user)
    logger.info(f"[billing] precharge check tokens: remaining={remaining}")
    if remaining < TOKENS_PER_MINUTE:
        raise InsufficientTokens("insufficient_tokens_start")

    await deduct_user_tokens(bridge.user, TOKENS_PER_MINUTE)
    bridge.tokens_billed_total += TOKENS_PER_MINUTE
    bridge.prepaid_minutes = 1
    await _send_client_event(bridge, {
        "type": "server.billing_tick",
        "minute": 1,
        "deducted": TOKENS_PER_MINUTE,
        "mode": "prepaid"
    })
    logger.info(f"[billing] precharged first minute (tokens) for bridge {bridge.id}")


async def _precharge_next_minute_or_hangup(bridge: BridgeSession) -> bool:
    """
    At a minute boundary: try to consume a free minute first. If none left,
    check tokens. If insufficient tokens -> notify + close. Else deduct tokens.
    Returns True if continued; False if hung up.
    """
    # free minutes first
    free = await get_user_free_minutes(bridge.user)
    logger.info(f"[billing] boundary check: free={free}")
    if free >= 1:
        await deduct_user_free_minutes(bridge.user, 1)
        bridge.free_minutes_used += 1
        bridge.prepaid_minutes += 1
        await _send_client_event(bridge, {
            "type": "server.billing_tick",
            "minute": bridge.prepaid_minutes,
            "deducted": 0,
            "mode": "free"
        })
        logger.info(f"[billing] consumed a free minute for bridge {bridge.id}, total_free_used={bridge.free_minutes_used}")
        return True

    # token path
    remaining = await get_user_remaining_tokens(bridge.user)
    logger.info(f"[billing] boundary check tokens: remaining={remaining}")
    if remaining < TOKENS_PER_MINUTE:
        await _send_client_event(bridge, {
            "type": "server.hangup",
            "reason": "insufficient_tokens",
            "detail": {"remaining_tokens": remaining}
        })
        bridge.end_reason = "insufficient_tokens"
        await bridge.close()
        return False

    await deduct_user_tokens(bridge.user, TOKENS_PER_MINUTE)
    bridge.tokens_billed_total += TOKENS_PER_MINUTE
    bridge.prepaid_minutes += 1
    await _send_client_event(bridge, {
        "type": "server.billing_tick",
        "minute": bridge.prepaid_minutes,
        "deducted": TOKENS_PER_MINUTE,
        "mode": "prepaid"
    })
    logger.info(f"[billing] prepaid minute {bridge.prepaid_minutes} for bridge {bridge.id}")
    return True


async def _billing_loop(bridge: BridgeSession):
    """
    PREPAID BILLING LOOP
      - Assumes the first minute has already been deducted (either free minute or tokens).
      - On each minute boundary thereafter, FIRST try to consume free minute, then tokens.
        If neither available, hang up immediately.
    """
    try:
        logger.info(f"[billing] starting billing loop for bridge {bridge.id}")
        if bridge.closed:
            return
        if bridge.started_at_monotonic is None:
            bridge.started_at_monotonic = monotonic()

        # Safety: ensure we've prepaid at least the first minute.
        if bridge.prepaid_minutes < 1:
            try:
                await _precharge_first_minute(bridge)
            except InsufficientTokens:
                await _send_client_event(bridge, {"type": "server.hangup", "reason": "insufficient_tokens"})
                bridge.end_reason = "insufficient_tokens"
                await bridge.close()
                return
            except Exception as e:
                logger.exception(f"[billing] precharge safety error: {e}")
                await _send_client_event(bridge, {"type": "server.hangup", "reason": "billing_error"})
                await bridge.close()
                return

        while not bridge.closed:
            elapsed = monotonic() - bridge.started_at_monotonic
            # Minute numbering: 0-59s => minute 1, 60-119s => minute 2, etc.
            current_minute_number = int(elapsed // 60) + 1

            # If we've entered a new minute (beyond prepaid), precharge before continuing.
            while not bridge.closed and current_minute_number > bridge.prepaid_minutes:
                ok = await _precharge_next_minute_or_hangup(bridge)
                if not ok:
                    return  # closed by hangup
                # After precharging, recompute elapsed in case we were delayed
                elapsed = monotonic() - bridge.started_at_monotonic
                current_minute_number = int(elapsed // 60) + 1

            await asyncio.sleep(0.5)

    except asyncio.CancelledError:
        logger.info(f"[billing] cancelled bridge={bridge.id}")
        return
    except Exception as e:
        logger.exception(f"[billing] loop error: {e}")
        await _send_client_event(bridge, {"type": "server.hangup", "reason": "billing_error"})
        await bridge.close()
        return


# ================================
# Usage accumulation & persistence
# ================================
async def _accumulate_usage(bridge: BridgeSession, usage: dict[str, Any]):
    """
    Merge an incoming usage dict from OpenAI into bridge.call_usage_buffer and compute cost.
    Protected by bridge.usage_lock.
    """
    if bridge is None:
        return

    async with bridge.usage_lock:
        buf = bridge.call_usage_buffer

        input_details = usage.get("input_token_details", {}) or {}
        output_details = usage.get("output_token_details", {}) or {}
        cached_details = input_details.get("cached_tokens_details", {}) or {}

        # raw numbers (default 0)
        input_audio = int(input_details.get("audio_tokens", 0) or 0)
        input_text = int(input_details.get("text_tokens", 0) or 0)
        cached_audio = int(cached_details.get("audio_tokens", 0) or 0)
        cached_text = int(cached_details.get("text_tokens", 0) or 0)
        output_audio = int(output_details.get("audio_tokens", 0) or 0)
        output_text = int(output_details.get("text_tokens", 0) or 0)
        output_tokens = int(usage.get("output_tokens", 0) or 0)

        # compute net (non-cached) input tokens
        net_input_audio = max(0, input_audio - cached_audio)
        net_input_text = max(0, input_text - cached_text)

        # accumulate
        buf["input_audio_tokens"] += net_input_audio
        buf["input_text_tokens"] += net_input_text
        buf["cached_audio_tokens"] += cached_audio
        buf["cached_text_tokens"] += cached_text

        if output_details:
            buf["output_audio_tokens"] += output_audio
            buf["output_text_tokens"] += output_text
        else:
            buf["output_text_tokens"] += output_tokens

        buf["last_usage"] = usage

        token_rates = {
            "input_audio_tokens": 0.00001,
            "input_text_tokens": 0.0000006,
            "output_audio_tokens": 0.00002,
            "output_text_tokens": 0.0000024,
            "cached_text_tokens": 0.0000003,
            "cached_audio_tokens": 0.0000003,
        }

        # recompute cost
        cost = sum(buf.get(k, 0) * v for k, v in token_rates.items())
        buf["cost"] = round(cost, 8)


async def _handle_openai_message(bridge: BridgeSession, message: str):
    """
    Call this when you receive a message (string) from OpenAI's datachannel or websocket.
    It will:
      - parse message JSON
      - handle transcription completed (append to text buffers)
      - handle response.done (extract assistant text and append)
      - accumulate usage if present
    """
    if bridge is None:
        return

    try:
        response = json.loads(message)
    except Exception:
        # non-json messages are ignored
        logger.debug("[oai] non-json message received")
        return

    # Save raw message quickly (we still use lock to prevent races on append)
    async with bridge.usage_lock:
        bridge.call_full_json.append(response)

    rtype = response.get("type")

    # Handle transcription completed
    if rtype == "conversation.item.input_audio_transcription.completed":
        logger.info(f"📩 Received input audio transcription completed for bridge {bridge.id}: {response.get('transcript')}")
        usage = response.get("usage", {}) or {}
        user_text = response.get("transcript", "") or ""
        ts = time.time()
        async with bridge.usage_lock:
            bridge.call_text_buffer += f"User : {user_text} "
            bridge.call_text_json_buffer.append({"role": "user", "text": user_text, "timestamp": ts})
        if usage:
            await _accumulate_usage(bridge, usage)

    # Handle final response
    elif rtype == "response.done":
        logger.info(f"📩 Received response done for bridge {bridge.id}")
        usage = response.get("response", {}).get("usage", {}) or {}
        assistant_text = ""
        outputs = []
        try:
            outputs = response.get("response", {}).get("output", []) or []
            # simple heuristic to extract assistant text
            if isinstance(outputs, list):
                for out in outputs:
                    if isinstance(out, dict):
                        # OpenAI output may have different shapes; attempt common keys
                        if out.get("role") == "assistant":
                            assistant_text = out.get("content", "") or out.get("text", "") or assistant_text
                            # sometimes nested content exists
                            if not assistant_text and isinstance(out.get("content"), list):
                                for c in out.get("content"):
                                    if isinstance(c, dict) and c.get("type") == "message":
                                        assistant_text = c.get("text", "") or assistant_text
                            break
        except Exception as e:
            logger.exception(f"[oai] extract assistant text failed: {e}")

        ts = time.time()
        if assistant_text:
            async with bridge.usage_lock:
                bridge.call_text_buffer += f"Assistant : {assistant_text} "
                bridge.call_text_json_buffer.append({"role": "assistant", "text": assistant_text, "timestamp": ts})

        if usage:
            await _accumulate_usage(bridge, usage)

    # generic: if message contains top-level "usage", accumulate
    else:
        usage = response.get("usage", {}) or response.get("response", {}).get("usage", {}) or {}
        if usage:
            await _accumulate_usage(bridge, usage)


async def _persist_bridge_usage(bridge: BridgeSession):
    """
    Persist buffer -> DB. Called when finalizing the call (BridgeSession.close already calls finish_call).
    """
    try:
        if not bridge.call_db_id:
            logger.info(f"[usage.persist] bridge {bridge.id} has no call_db_id, skipping persist.")
            return

        async with bridge.usage_lock:
            full_text = (bridge.call_text_buffer or "").strip()
            full_json_transcript = bridge.call_full_json or []
            openai_usage_buf = bridge.call_usage_buffer or {}
            cost = Decimal(str(openai_usage_buf.get("cost", 0.0)))

        # compute call_duration in seconds using started_at_wall -> now (if available)
        call_duration = 0
        if bridge.started_at_wall:
            call_duration = int((timezone.now() - bridge.started_at_wall).total_seconds())

        update_kwargs = {
            "ended_at": timezone.now(),
            "duration_sec": call_duration,
            "transcript_text": full_text,
            "transcript_json": full_json_transcript,
            "openai_usage": openai_usage_buf,
            "openai_cost": cost,
            "end_reason": bridge.end_reason or "",
            "recording_user_path": bridge.record_user_path or "",
            "recording_ai_path": bridge.record_ai_path or "",
            "recording_merged_path": bridge.record_merged_path or "",
        }

        await _update_voicecall_row(call_id=bridge.call_db_id, update_kwargs=update_kwargs)
        logger.info(f"[usage.persist] persisted usage for bridge {bridge.id}")

    except Exception as e:
        logger.exception(f"[usage.persist] failed for bridge {bridge.id}: {e}")


# ================================
# OpenAI WebRTC connect
# ================================
async def connect_openai_pc(bridge: BridgeSession):
    pc = RTCPeerConnection()
    bridge.pc_openai = pc
    logger.info(f"[oai] creating OpenAI RTCPeerConnection for bridge {bridge.id}")

    dc = pc.createDataChannel("oai-events")
    bridge.dc_openai = dc

    @dc.on("open")
    def _():
        logger.info(f"[oai] datachannel open for bridge {bridge.id}")
        payload = {
            "type": "session.update",
            "session": {"instructions": bridge.persona_prompt, "voice": bridge.voice},
        }
        try:
            dc.send(json.dumps(payload))
            logger.info(f"[oai] sent session update payload: {payload}")
        except Exception:
            logger.info("[oai] session.update send failed")

    @dc.on("message")
    def _(msg):
        try:
            if isinstance(msg, bytes):
                return
            # forward to client quickly (non-blocking)
            if bridge.dc_client and getattr(bridge.dc_client, "readyState", "") == "open":
                bridge.dc_client.send(msg)
            # schedule async processing (non-blocking)
            try:
                asyncio.create_task(_handle_openai_message(bridge, msg))
            except Exception as e:
                logger.exception(f"[oai] scheduling _handle_openai_message failed: {e}")

            logger.info(f"[oai] forwarded message to client: {msg}")
        except Exception as e:
            logger.exception(f"[oai] dc message error: {e}")

    pc.addTrack(bridge.to_openai_track)

    @pc.on("track")
    def on_openai_track(track):
        logger.info(f"[oai] remote track {track.kind}")
        if track.kind == "audio":
            fwd = RELAY.subscribe(track)
            bridge.to_browser_track.source = fwd

    offer = await pc.createOffer()
    await pc.setLocalDescription(offer)

    sdp_url = f"https://api.openai.com/v1/realtime?model={bridge.model}"
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/sdp",
        "OpenAI-Beta": "realtime=v1",
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(sdp_url, headers=headers, data=offer.sdp) as resp:
            if resp.status not in (200, 201):
                text = await resp.text()
                logger.error(f"[oai] SDP exchange failed: {resp.status} {text}")
                raise RuntimeError("OpenAI SDP exchange failed")
            answer_sdp = await resp.text()

    await pc.setRemoteDescription(RTCSessionDescription(sdp=answer_sdp, type="answer"))
    logger.info(f"[oai] connected bridge={bridge.id}")


# ================================
# Browser WebRTC connect
# ================================
async def connect_browser_pc(bridge: BridgeSession, client_offer: RTCSessionDescription):
    """
    Create the browser RTCPeerConnection and answer, then PRE-CHARGE FIRST MINUTE,
    then start the prepaid per-minute billing loop
    """
    user_id = str(getattr(bridge.user, "id", "anon"))
    pc = RTCPeerConnection(RTCConfiguration(iceServers=_ice_servers_for(user_id)))
    bridge.pc_browser = pc
    logger.info(f"[client] creating browser RTCPeerConnection for bridge {bridge.id}")

    @pc.on("datachannel")
    def on_datachannel(channel):
        bridge.dc_client = channel
        logger.info(f"[client] datachannel '{channel.label}' open")

        @channel.on("message")
        def _(msg):
            try:
                if isinstance(msg, bytes):
                    return
                if bridge.dc_openai and bridge.dc_openai.readyState == "open":
                    bridge.dc_openai.send(msg)
                    logger.info(f"[client] forwarded message to OpenAI: {msg}")
            except Exception as e:
                logger.exception(f"[client] dc forward error: {e}")

    @pc.on("track")
    def on_browser_track(track):
        logger.info(f"[client] remote track {track.kind}")
        if track.kind == "audio":
            bridge.browser_in_track = RELAY.subscribe(track)
            bridge.to_openai_track.source = bridge.browser_in_track

    # Allow sending audio to the browser (we'll plug OAI later)
    pc.addTrack(bridge.to_browser_track)

    await pc.setRemoteDescription(client_offer)
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)
    logger.info(f"[client] answered bridge={bridge.id}")

    # Mark start time
    bridge.started_at_monotonic = monotonic()

    # PRE-CHARGE FIRST MINUTE before launching the loop
    try:
        await _precharge_first_minute(bridge)
    except InsufficientTokens:
        await _send_client_event(bridge, {"type": "server.hangup", "reason": "insufficient_tokens"})
        bridge.end_reason = "insufficient_tokens"
        await bridge.close()
        raise PermissionError("Insufficient tokens to start the call.")
    except Exception as e:
        logger.exception(f"[billing] failed to precharge first minute: {e}")
        await _send_client_event(bridge, {"type": "server.hangup", "reason": "billing_error"})
        bridge.end_reason = "billing_error"
        await bridge.close()
        raise RuntimeError("Billing error during start.")

    # Start billing loop (prepaid minute 1 already deducted)
    bridge.billing_task = asyncio.create_task(_billing_loop(bridge))

    return pc.localDescription


@csrf_exempt
async def get_turn_ice(request: HttpRequest):
    """
    Return TURN credentials for the current user.

    If USE_STATIC_TURN = True → static creds (IP-based, testuser/testpass)
    Else → ephemeral creds (REST/HMAC, requires coturn `use-auth-secret`).
    """
    if request.method != "GET":
        return _cors(JsonResponse({"message":messages.METHOD_NOT_ALLOWED}, status=405), request)

    # Auth (reuse your JWT logic)
    try:
        user = await authenticate_request(request)
    except Exception:
        return _cors(JsonResponse({"message":messages.UNAUTHORIZED}, status=401), request)

    # TTL (default 1h, clamp 5 min .. 2h)
    try:
        ttl = int(request.GET.get("ttl", "3600"))
        ttl = max(300, min(ttl, 7200))
    except Exception:
        ttl = 3600

    # ----------------------
    # Static mode (for now)
    # ----------------------
    if USE_STATIC_TURN:
        logger.info("Using static TURN credentials mode.")
        if not TURN_PUBLIC_IP:  # sanity check
            return _cors(JsonResponse({"message":messages.TURN_NOT_CONFIGURED_ON_SERVER }, status=503), request)
        payload = {
            "urls": [
                # "turn:turn.my-girl.online:3478?transport=udp",
                # "turn:turn.my-girl.online:3478?transport=tcp",
                f"turns:{TURN_PUBLIC_IP}:5349?transport=tcp"
            ],
            "username": "testuser",   # must match coturn `user=`
            "credential": "testpass", # must match coturn `user=`
            "ttl": ttl,
        }
        return _cors(JsonResponse(payload, status=200), request)

    # ----------------------
    # Dynamic ephemeral mode (future)
    # ----------------------
    if not TURN_SECRET or not TURN_PUBLIC_IP:
        return _cors(JsonResponse({"message": messages.TURN_NOT_CONFIGURED_ON_SERVER}, status=503), request)

    expiry = int(time.time()) + ttl
    username = f"{expiry}:{getattr(user, 'id', 'anon')}"
    digest = hmac.new(TURN_SECRET.encode("utf-8"), username.encode("utf-8"), hashlib.sha1).digest()
    credential = base64.b64encode(digest).decode("utf-8")

    payload = {
        "urls": [
            # f"stun:{TURN_PUBLIC_IP}:3478",
            # f"turn:{TURN_PUBLIC_IP}:3478?transport=udp",
            # f"turn:{TURN_PUBLIC_IP}:3478?transport=tcp",
            f"turns:{TURN_PUBLIC_IP}:5349?transport=tcp"
        ],
        "username": username,
        "credential": credential,
        "ttl": ttl,
    }
    return _cors(JsonResponse(payload, status=200), request)


@csrf_exempt
async def webrtc_bridge_start(request: HttpRequest):
    """
    Browser sends: { sdp, type, avatar_id? }
    We:
      1) auth (+ optional allowlist)
      2) build persona + voice
      3) connect to OpenAI
      4) accept browser offer and return answer
      5) PRE-CHARGE first minute and start prepaid billing loop
    """
    # OPTIONS/CORS
    if request.method == "OPTIONS":
        resp = JsonResponse({"ok": True})
        origin = request.headers.get("Origin")
        if origin in getattr(settings, "CORS_ALLOWED_ORIGINS", []):
            resp["Access-Control-Allow-Origin"] = origin
        resp["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        resp["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        return resp

    if request.method != "POST":
        return _cors(JsonResponse({"message":messages.METHOD_NOT_ALLOWED}, status=405), request)

    # Auth
    try:
        user = await authenticate_request(request)
        # ALLOW start if user has free minutes OR enough tokens
        remaining_tokens = await get_user_remaining_tokens(user)
        free_minutes = await get_user_free_minutes(user)
        logger.info(f"{free_minutes} {type(free_minutes)}")
        if remaining_tokens < TOKENS_PER_MINUTE and free_minutes < 1:
            return _cors(JsonResponse({"message":messages.INSUFFICIENT_TOKENS_TO_START_CALL }, status=403), request)
        logger.info(f"[auth] user {user.id} authenticated (tokens={remaining_tokens}, free_minutes={free_minutes})")
    except PermissionError as e:
        return _cors(JsonResponse({"message": str(e)}, status=401), request)
    except Exception:
        return _cors(JsonResponse({"message":messages.UNAUTHORIZED}, status=401), request)

    # Optional allow-list check
    if getattr(settings, "VOICE_CALL_ENABLE_FOR_SPECIFIC_USERS", False):
        allowed = {"bipin@taglineinfotech.com", "pts@taglineinfotech.com", "payal@yopmail.com"}
        email = getattr(user, "email", "") or ""
        if email not in allowed:
            return _cors(JsonResponse({"message":messages.VOICE_CALL_ENABLE_FOR_SPECIFIC_USERS }, status=403), request)

    if not OPENAI_API_KEY:
        return _cors(JsonResponse({"message":messages.OPENAI_CONFIG_ERROR}, status=500), request)

    # Body
    try:
        body = json.loads(request.body.decode("utf-8")) if request.body else {}
        offer_sdp = body.get("sdp")
        offer_type = body.get("type")
        avatar_id = body.get("avatar_id")
        model = body.get("model") or DEFAULT_MODEL
        ian = body.get("input_audio_noise_reduction")
        if ian is not None:
            _ = InputAudioNoiseReduction(**ian)
        if not offer_sdp or not offer_type:
            return _cors(JsonResponse({"message":messages.MISSING_SDP_TYPE}, status=400), request)
    except ValidationError as ve:
        return _cors(JsonResponse({"message":messages.INVALID_INPUT_AUDIO_NOISE_REDUCTION, "details": ve.errors()}, status=400), request)
    except Exception:
        return _cors(JsonResponse({"message": messages.INVALID_JSON}, status=400), request)

    # Persona
    try:
        persona_prompt, detected_voice = await build_persona_prompt(avatar_id)
        voice = (detected_voice or "alloy").lower()
        logger.info(f"[persona] created persona for avatar {avatar_id}: {persona_prompt}, voice={voice}")
    except Avatar.DoesNotExist:
        return _cors(JsonResponse({"message": messages.AVATAR_NOT_FOUND}, status=404), request)
    except Exception:
        persona_prompt, voice = ("You are a helpful AI assistant.", "alloy")

    bridge_id = str(uuid.uuid4())
    bridge = BridgeSession(
        id=bridge_id,
        user=user,
        avatar_id=avatar_id,
        persona_prompt=persona_prompt,
        voice=voice,
        model=model,
    )
    BRIDGES[bridge_id] = bridge

    # Create VoiceCall row now
    try:
        call = await database_sync_to_async(create_call)(
            bridge_id=bridge_id,
            user=user,
            avatar=(await get_avatar(avatar_id)) if avatar_id else None,
            model=model,
            voice=voice,
        )
        bridge.call_db_id = str(call.id)
        bridge.started_at_wall = timezone.now()
    except Exception as e:
        logger.exception(f"[db] failed to create VoiceCall: {e}")

    # Connect to OpenAI
    try:
        await connect_openai_pc(bridge)
    except Exception as e:
        logger.error(f"[bridge] OpenAI connection failed: {e}")
        await bridge.close()
        BRIDGES.pop(bridge_id, None)
        return _cors(JsonResponse({"message": messages.OPENAI_CONNECT_FAILED, "details": str(e)}, status=502), request)

    # Accept browser (does PRECHARGE internally)
    try:
        answer = await connect_browser_pc(bridge, RTCSessionDescription(offer_sdp, offer_type))
    except PermissionError as e:
        # Not enough tokens to precharge minute 1 (also covers lack of free minutes)
        return _cors(JsonResponse({"message": messages.INSUFFICIENT_TOKENS_TO_START_CALL}, status=403), request)
    except Exception as e:
        logger.error(f"[bridge] Browser connection failed: {e}")
        await bridge.close()
        BRIDGES.pop(bridge_id, None)
        return _cors(JsonResponse({"message": messages.BROWSER_OPENAI_CONNECT_FAILED, "details": str(e)}, status=500), request)

    return _cors(JsonResponse({
        "bridge_id": bridge_id,
        "sdp": answer.sdp,
        "type": answer.type,
        "model": model,
        "voice": voice,
    }, status=200), request)


@csrf_exempt
async def webrtc_bridge_stop(request: HttpRequest, bridge_id: str):
    """
    Explicit hangup from the client. We also auto-hangup on low tokens or any billing error.
    """
    try:
        user = await authenticate_request(request)
    except Exception:
        user = None

    bridge = BRIDGES.pop(str(bridge_id), None)
    if bridge:
        bridge.end_reason = "client_stop"
        await bridge.close()
        logger.info(f"[bridge] closed bridge {bridge_id}")
    return JsonResponse({"ok": True, "bridge_id": bridge_id})
