import os
import threading
import time
import logging
from io import BytesIO

import requests
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from openai import OpenAI
from PIL import Image

from account.models import User
from chat.models import Chat

from .models import Avatar
from .models import PendingImageJob
from .enum import ImageGenerationStatus
from .models import GuestAvatarMapping

DEFAULT_BACKGROUND_LIST = [
    "on a sunny beach",
    "in a cozy cafe",
    "in a green garden",
    "in a modern living room",
    "on a bustling city street",
    "at a night market",
    "in a library full of books",
    "on a snowy mountain",
    "at a music festival",
    "in front of a colorful graffiti wall",
    "under cherry blossom trees",
    "in a candle-lit room",
    "at a tropical waterfall",
    "inside a vintage train",
    "at a rooftop bar with city lights",
    "beside a crystal-clear lake",
    "under the northern lights",
    "in a sunflower field",
    "on a cliff by the ocean",
    "inside a bamboo forest",
    "in a jungle with waterfalls",
    "at a desert canyon at sunset",
    "in a neon-lit Tokyo alleyway",
    "inside a futuristic cyberpunk city",
    "on a glass skyscraper rooftop",
    "in a chic art gallery",
    "inside a retro arcade with neon lights",
    "inside a stylish co-working café",
    "in a Moroccan riad courtyard",
    "inside a Parisian café terrace",
    "in a fairytale castle courtyard",
    "inside a gothic cathedral",
    "in a steampunk-inspired workshop",
    "at a vibrant street carnival",
    "in a dreamy fantasy meadow",
    "by a fireplace in a wooden cabin",
    "inside a minimalist Japanese tea room",
    "in a boho-style bedroom with fairy lights",
    "at a retro 80s diner",
    "inside a luxurious spa room",
    "inside a modern art museum",
    "at a carnival with a Ferris wheel",
    "on a yacht party",
    "at a tropical beach bonfire",
]

logger = logging.getLogger(__name__)

def wait_for_image_generation(job: PendingImageJob, timeout: int = 300):
    """
    Polls a PendingImageJob until it completes, fails, or times out.

    Args:
        job (PendingImageJob): The job to monitor.
        timeout (int): Maximum time to wait in seconds.

    Returns:
        bool: True if completed, False otherwise.
    """
    start_time = time.time()
    while time.time() - start_time < timeout:
        job.refresh_from_db()
        if job.status == ImageGenerationStatus.COMPLETED:
            logger.info(f"Image generation job {job.job_id} completed successfully.")
            return True
        if job.status == ImageGenerationStatus.FAILED:
            logger.error(f"Image generation job {job.job_id} failed: {job.error}")
            return False
        time.sleep(5)  # Poll every 5 seconds
    logger.warning(f"Image generation job {job.job_id} timed out after {timeout} seconds.")
    return False


def migrate_guest_avatars(request, user):
    device_id = request.data.get("device_id")
    if not device_id:
        return

    # Find all avatar IDs for this guest device
    avatar_ids = list(
        GuestAvatarMapping.objects.filter(user__device_id=device_id).values_list(
            "avatar_id", flat=True
        )
    )

    if not avatar_ids:
        return

    # Update avatars in one query
    Avatar.objects.filter(id__in=avatar_ids, user__isnull=True).update(user=user)

    # Update chats in one query
    Chat.objects.filter(avatar_id__in=avatar_ids, user__isnull=True).update(user=user)

    # Remove guest mappings
    GuestAvatarMapping.objects.filter(user__device_id=device_id).delete()
    return avatar_ids


def generate_and_store_images(
    prompt: str,
    backgrounds: list[str],
    paths: list[str],
    user_id: int = None,
    mode: str = None,
):
    try:
        user = User.objects.get(pk=user_id) if user_id else None
    except User.DoesNotExist:
        user = None
    print(user)
    responses = []

    base_response = requests.post(
        f"{settings.IMAGE_GENERATION_API_URL}/generate/",
        json={"prompt": prompt, "height": 992, "width": 768},
    )
    responses.append(base_response)

    for bg in backgrounds:
        var_prompt = f"{prompt} The background should be {bg}."
        r = requests.post(
            f"{settings.IMAGE_GENERATION_API_URL}/generate/",
            json={"prompt": var_prompt, "height": 992, "width": 768},
        )
        responses.append(r)

    job_ids = []
    for r in responses:
        try:
            job_ids.append(r.json()["job_id"])
        except Exception as e:
            print(f"Error parsing job ID: {e}, response: {r.text}")

    success = True
    for job_id, path in zip(job_ids, paths):
        for _ in range(60):
            try:
                status = requests.get(
                    f"{settings.IMAGE_GENERATION_API_URL}/status/{job_id}"
                ).json()
                print(f"Image generation status for job {status}")
            except Exception as e:
                print(f"Error fetching status: {e}")
                time.sleep(2)
                continue

            if status["status"] == "COMPLETED":
                img = requests.get(
                    f"{settings.IMAGE_GENERATION_API_URL}/image/{job_id}"
                ).content
                default_storage.save(path, ContentFile(img))
                break
            elif status["status"] == "FAILED":
                print(f"Image generation failed for job {job_id}")
                success = False
                break
            time.sleep(2)

    # refund credits if this was an extra image and generation failed
    if not success and mode in ("image_generation", "chat_message"):
        user.update_used_tokens(-2)


def generate_avatar_images_threaded(
    prompt: str,
    backgrounds: list[str],
    paths: list[str],
    user_id: int = None,
    mode: str = None,
):
    thread = threading.Thread(
        target=generate_and_store_images,
        args=(prompt, backgrounds, paths, user_id, mode),
        daemon=True,
    )
    thread.start()


def compress_and_save_image(
    content: bytes, path: str, max_size=(1080, 1080), quality=80
) -> str:
    """
    Compress and save an image to Django storage.

    Args:
        content (bytes): Raw image content (e.g., from requests or file.read()).
        path (str): File path in storage (e.g., 'avatars/avatar123.jpg').
        max_size (tuple): Max (width, height) to resize to.
        quality (int): JPEG quality (1–100).

    Returns:
        str: Final storage URL of the saved image.
    """
    img = Image.open(BytesIO(content))

    # Convert if needed
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")

    # Resize down
    img.thumbnail(max_size, Image.LANCZOS)

    # Save compressed
    buffer = BytesIO()
    img.save(buffer, format="JPEG", optimize=True, quality=quality)
    buffer.seek(0)

    # Save to storage
    default_storage.save(path, ContentFile(buffer.read()))
    return default_storage.url(path)


def get_gender_from_persona_type(persona_type):
    """
    Determine gender from persona type.
    Since we only have 2 persona types: Girlfriend (female) and Boyfriend (male)
    Returns tuple: (is_female, gender_description)
    """
    import logging
    logger = logging.getLogger(__name__)
    
    # Case-insensitive gender detection
    persona_lower = persona_type.lower() if persona_type else ""
    is_female = "girlfriend" in persona_lower
    gender_desc = "beautiful woman" if is_female else "handsome man"
    
    logger.info(f"🎭 GENDER DETECTION: Persona type '{persona_type}' → {'Female' if is_female else 'Male'} ({gender_desc})")
    
    return is_female, gender_desc


def generate_ai_prompt_sync(full_prompt_text):
    import logging
    logger = logging.getLogger(__name__)
    
    logger.info(f"🎨 AVATAR PROMPT INPUT: {full_prompt_text}")
    
    system_prompt = (
        "You are an expert prompt engineer for AI image generation, specifically optimized for Alpha-VLLM/Lumina-Image-2.0. "
        "CRITICAL: Always explicitly specify gender as 'male' or 'female' - never use ambiguous terms like 'person' or 'individual'. "
        "Infer gender from persona type: 'Girlfriend' → female, 'Boyfriend' → male. "
        "Always include every single detail provided about appearance, mood, setting, and personality. "
        "Do not skip or merge traits like tattoos, hairstyle, clothing, environment, or vibe. "
        "Create a single polished prompt under 60 words, compact but complete. "
        "Ensure the result is photorealistic, lifelike, and reflects the avatar's full identity. "
        "Use strong gender indicators: 'beautiful woman', 'handsome man', 'feminine features', 'masculine features'."
    )
    
    logger.info(f"🤖 AVATAR SYSTEM PROMPT: {system_prompt}")
    
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": full_prompt_text},
        ],
        temperature=0.7,
    )
    
    optimized_prompt = response.choices[0].message.content.strip()
    logger.info(f"✨ AVATAR OPTIMIZED PROMPT: {optimized_prompt}")
    
    return optimized_prompt
