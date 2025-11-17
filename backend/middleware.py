import base64
import json
import os

from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA
from Crypto.Random import get_random_bytes
from django.conf import settings
from django.http import JsonResponse
from django.utils.deprecation import MiddlewareMixin
from backend import messages 


class PackageTokenMiddleware(MiddlewareMixin):
    """
    Decrypts X-Package-Token (RSA PKCS1 v1.5) and attaches:
      - request.device_info (dict)
      - request.source (str: packageName, Origin, or Referer)
    """

    def process_request(self, request):
        request.device_info = {}
        request.source = None

        try:
            # DRF provides request.headers; plain Django uses META
            header_name = "X-Package-Token"
            print(f"PackageToken: Header Name: {header_name}")
            encrypted_token = (
                getattr(request, "headers", None) and request.headers.get(header_name)
            ) or request.META.get(f"HTTP_{header_name.upper().replace('-','_')}")
            print(f"PackageToken: Encrypted Token: {encrypted_token}")
            if encrypted_token:
                private_key_path = os.getenv("PRIVATE_KEY_PATH", "private_key.pem")
                with open(private_key_path, "rb") as f_key:
                    private_key = RSA.import_key(f_key.read())

                cipher = PKCS1_v1_5.new(private_key)

                # Normalize and base64-decode token
                encrypted_token_clean = "".join(str(encrypted_token).split())
                encrypted_bytes = base64.b64decode(encrypted_token_clean)

                # Decrypt with sentinel
                sentinel = get_random_bytes(32)
                decrypted_bytes = cipher.decrypt(encrypted_bytes, sentinel)

                # If decrypt failed, decrypted_bytes == sentinel
                if decrypted_bytes == sentinel:
                    # fall back to Origin/Referer if present
                    origin = (
                        (
                            getattr(request, "headers", None)
                            and request.headers.get("Origin")
                        )
                        or request.META.get("HTTP_ORIGIN")
                        or (
                            getattr(request, "headers", None)
                            and request.headers.get("Referer")
                        )
                        or request.META.get("HTTP_REFERER")
                    )
                    request.device_info = {}
                    request.source = origin
                    return

                try:
                    device_info = json.loads(decrypted_bytes.decode("utf-8"))
                except json.JSONDecodeError:
                    device_info = {}

                package_name = None
                if isinstance(device_info, dict):
                    # your client sets this field
                    package_name = device_info.get("packageName")

                request.device_info = (
                    device_info if isinstance(device_info, dict) else {}
                )
                request.source = package_name or self._origin_or_referer(request)
                # ✅ Whitelist check
                allowed = getattr(settings, "ALLOWED_PACKAGES", [])
                if allowed and package_name not in allowed:
                    return JsonResponse(
                        {
                            "message":messages.UNAUTHORIZED_APP_SOURCE,
                            "success": False,
                            "status_code": 403,
                            "data": {},
                        },
                        status=403,
                    )
            else:
                request.source = self._origin_or_referer(request)
        except Exception as e:
            # keep going; just leave defaults
            print(f"PackageToken: [Token Decode Error] {e}")
            request.device_info = {}
            request.source = self._origin_or_referer(request)

    def _origin_or_referer(self, request):
        return (
            (getattr(request, "headers", None) and request.headers.get("Origin"))
            or request.META.get("HTTP_ORIGIN")
            or (getattr(request, "headers", None) and request.headers.get("Referer"))
            or request.META.get("HTTP_REFERER")
        )
