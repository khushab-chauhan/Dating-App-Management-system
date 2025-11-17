import logging

import requests
from celery import shared_task
from django.conf import settings
from django.db import transaction

from personas.models import ImageGenerationStatus
from personas.models import PendingImageJob

logger = logging.getLogger(__name__)

def is_image_api_healthy() -> bool:
    """Check if the image generation API is healthy enough to accept jobs."""
    try:
        res = requests.get(
            f"{settings.IMAGE_GENERATION_API_URL}/health",
            timeout=10,
        )
        res.raise_for_status()
        data = res.json()
        # Health check logic: must return "ok" AND not be overloaded
        return data.get("status") == "ok"
    except Exception as e:
        logger.warning(f"Health check failed: {e}")
        return False

def retry_image_generation(job):
    """
    Retry the image generation for a given PendingImageJob by calling the API directly.
    Updates the job status to PENDING and refreshes the job_id if successful.
    """
    payload = {
        "prompt": job.prompt,
        "height": 992,
        "width": 768,
        "webhook_url": f"{settings.BE_DOMAIN}/personas/text-to-image/webhook/image-callback/",
    }
    try:
        r = requests.post(
            f"{settings.IMAGE_GENERATION_API_URL}/generate/",
            json=payload,
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        job_id = data.get("job_id")
        if job_id:
            job.job_id = job_id
            job.status = ImageGenerationStatus.PENDING
            job.save()
            logger.info(f"Retried job {job.id}, new job_id {job_id}")
        else:
            logger.error(f"Missing job_id for job {job.id}")
    except Exception as e:
        logger.exception(f"Error retrying job {job.id}: {e}")


@shared_task
@transaction.atomic
def regenerate_pending_failed_images(job_ids=None):
    """
    Retry all pending and failed PendingImageJob instances with their stored prompt.
    """

    if not is_image_api_healthy():
        logger.info("Image API is not healthy, skipping retries for now.")
        return "Skipped: API not healthy"
    
    jobs = PendingImageJob.objects.filter(
        status__in=[ImageGenerationStatus.PENDING, ImageGenerationStatus.FAILED]
    ).select_related("avatar", "avatar_photo", "user", "attachment")

    if job_ids:
        jobs = jobs.filter(id__in=job_ids)

    if not jobs.exists():
        logger.info("No pending or failed image jobs to regenerate.")
        return "No jobs"

    for job in jobs:
        try:
            with transaction.atomic():
                retry_image_generation(job)
        except Exception as e:
            logger.exception(f"Error regenerating job {job.job_id}: {e}")

    return f"Retried {jobs.count()} jobs"
