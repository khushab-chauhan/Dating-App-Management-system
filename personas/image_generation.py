# personas/services/image_generation.py

import logging
from typing import Optional

import requests
from django.conf import settings

from account.models import GuestUser
from account.models import User
from personas.models import Avatar

from .models import ImageGenerationStatus  # your enum/choices
from .models import PendingImageJob

logger = logging.getLogger(__name__)

def start_image_generation_with_webhook(
    *, avatar: Avatar, prompt: str, target_path: str, user: Optional[User], mode: Optional[str], attachment=None
) -> Optional[PendingImageJob]:
    """
    Send one /generate/ with webhook_url and persist a PendingImageJob row.
    Now links the job with an attachment if provided.
    """
    
    payload = {
        # "prompt": (
        #         "Follow all instructions in the given prompt to generate the image. "
        #         "The image must not include any sexual or explicit content. "
        #         "Avoid crop tops, shorts, sleeveless outfits, or revealing designs. "
        #         "Clothes should look appropriate for formal, cultural, or casual wear with full coverage "
        #         "such as long dresses, robes, long-sleeve shirts, full-length pants, or traditional outfits. "
        #         + prompt
        #     ),
        "prompt": prompt,
        "height": 992,
        "width": 768,
        "webhook_url": f"{settings.BE_DOMAIN}/personas/text-to-image/webhook/image-callback/",
    }
    try:
        user = None if isinstance(user, GuestUser) else user 
        r = requests.post(
            f"{settings.IMAGE_GENERATION_API_URL}/generate/",
            json=payload,
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        job_id = data.get("job_id")
        if not job_id:
            logger.error("Generation accepted but missing job_id: %s", data)
            return None

        if mode == "image_generation":
            avatar_photo = avatar.photos.filter(image=target_path).first()
        else:
            avatar_photo = None

        job = PendingImageJob.objects.create(
            job_id=job_id,
            prompt=prompt,
            avatar=avatar,
            avatar_photo=avatar_photo,
            attachment=attachment,  # Link the attachment to the job
            user=user,
            mode=mode,
            file_path=target_path,
            status=ImageGenerationStatus.PENDING,
        )
        return job

    except Exception as e:
        logger.exception("Error requesting generation: %s", e)
        return None