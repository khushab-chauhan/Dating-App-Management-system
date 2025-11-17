# voice/urls.py
from django.urls import path

from .views import realtime_session_view
from .views import webrtc_bridge_start
from .views import webrtc_bridge_stop
from .views import get_turn_ice

urlpatterns = [
    path("session/", realtime_session_view, name="realtime_session"),
    path("webrtc/start/", webrtc_bridge_start),
    path("webrtc/stop/<uuid:bridge_id>/", webrtc_bridge_stop),
    path("webrtc/turn-ice/", get_turn_ice, name="get_turn_ice"),


]
