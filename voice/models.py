import uuid

from django.conf import settings
from django.db import models

from backend.models import BaseModel
from backend.models import SoftDeletionModel


class VoiceCall(BaseModel,SoftDeletionModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bridge_id = models.CharField(max_length=64, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    avatar = models.ForeignKey("personas.Avatar", null=True, blank=True, on_delete=models.SET_NULL)
    model = models.CharField(max_length=128)
    voice = models.CharField(max_length=64)
    started_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    duration_sec = models.IntegerField(default=0)

    # tokens_billed can remain (legacy prepaid minute tokens)
    tokens_billed = models.IntegerField(default=0)
    
    # New fields for storing transcripts / OAI usage / cost
    transcript_text = models.TextField(blank=True, default="")
    transcript_json = models.JSONField(default=list, blank=True)
    openai_usage = models.JSONField(default=dict, blank=True)
    openai_cost = models.DecimalField(max_digits=10, decimal_places=6, default=0)

    end_reason = models.CharField(max_length=64, blank=True, default="")
    recording_user_path = models.CharField(max_length=512, blank=True, default="")
    recording_ai_path = models.CharField(max_length=512, blank=True, default="")
    recording_merged_path = models.CharField(max_length=512, blank=True, default="")
    extra = models.JSONField(default=dict, blank=True)

