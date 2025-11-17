# voice/db_helpers.py
from datetime import datetime
from math import ceil

from django.db import transaction
from django.utils import timezone

from .models import VoiceCall

TOKENS_PER_MINUTE = 5

def create_call(
    *, bridge_id: str, user, avatar, model: str, voice: str
) -> VoiceCall:
    return VoiceCall.objects.create(
        bridge_id=bridge_id,
        user=user,
        avatar=avatar,
        model=model,
        voice=voice,
    )


@transaction.atomic
def finish_call(
    call_id,
    *,
    end_reason: str,
    tokens_billed: int,
    started_at: datetime,
    recording_user_path: str = "",
    recording_ai_path: str = "",
    recording_merged_path: str = "",
):
    ended_at = timezone.now()
    duration_sec = max(0, int((ended_at - started_at).total_seconds()))
    print("tokens_billed", tokens_billed, duration_sec)
    if not tokens_billed or tokens_billed == 0:
        tokens_billed = ceil(duration_sec * TOKENS_PER_MINUTE / 60)
    VoiceCall.objects.select_for_update().filter(id=call_id).update(
        ended_at=ended_at,
        duration_sec=duration_sec,
        tokens_billed=tokens_billed,
        end_reason=end_reason,
        recording_user_path=recording_user_path or "",
        recording_ai_path=recording_ai_path or "",
        recording_merged_path=recording_merged_path or "",
    )
