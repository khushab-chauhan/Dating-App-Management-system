import os
from PIL import Image
from concurrent.futures import ThreadPoolExecutor, as_completed
from django.core.management.base import BaseCommand
from django.conf import settings  # ✅ import settings to get MEDIA_ROOT dynamically


class Command(BaseCommand):
    help = "Compress all images under /media to be <= 500KB"

    MAX_SIZE = 500 * 1024  # 500 KB
    MAX_WORKERS = os.cpu_count() or 5  # auto-adjust threads

    def handle(self, *args, **kwargs):
        media_root = getattr(settings, "MEDIA_ROOT", None)
        if not media_root:
            self.stdout.write(self.style.ERROR("❌ MEDIA_ROOT is not set in settings!"))
            return

        self.stdout.write(self.style.WARNING(f"🔍 Scanning {media_root} for large images..."))

        images = []
        for root, _, files in os.walk(media_root):
            for filename in files:
                filepath = os.path.join(root, filename)
                if self.is_image(filepath):
                    if os.path.getsize(filepath) > self.MAX_SIZE:
                        images.append(filepath)

        self.stdout.write(self.style.WARNING(f"Found {len(images)} images to compress."))

        with ThreadPoolExecutor(max_workers=self.MAX_WORKERS) as executor:
            futures = {executor.submit(self.compress_image, f): f for f in images}
            for future in as_completed(futures):
                filepath = futures[future]
                try:
                    future.result()
                except Exception as e:
                    self.stdout.write(self.style.ERROR(f"❌ Error processing {filepath}: {e}"))

        self.stdout.write(self.style.SUCCESS("✅ Compression completed!"))

    def is_image(self, filepath):
        return filepath.lower().split(".")[-1] in ["jpg", "jpeg", "png", "webp"]

    def compress_image(self, filepath):
        """Compress the image until it's under 500KB"""
        self.stdout.write(self.style.WARNING(f"⚡ Compressing: {filepath}"))

        img = Image.open(filepath)
        img_format = img.format or "JPEG"

        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")

        width, height = img.size
        quality = 85

        while True:
            temp_path = filepath + ".tmp"
            img.save(
                temp_path,
                format=img_format,
                optimize=True,
                quality=quality,
                progressive=True,
            )
            new_size = os.path.getsize(temp_path)

            if new_size <= self.MAX_SIZE:
                os.replace(temp_path, filepath)
                self.stdout.write(self.style.SUCCESS(
                    f"✅ {filepath} compressed to {new_size // 1024} KB"
                ))
                break

            if new_size > self.MAX_SIZE:
                if width > 400 and height > 400:
                    width = int(width * 0.85)
                    height = int(height * 0.85)
                    img = img.resize((width, height), Image.LANCZOS)
                    continue
                if quality > 20:
                    quality -= 5
                    continue

            webp_path = filepath.rsplit(".", 1)[0] + ".webp"
            img.save(webp_path, "WEBP", quality=80, method=6)
            webp_size = os.path.getsize(webp_path)
            if webp_size <= self.MAX_SIZE:
                os.remove(temp_path)
                self.stdout.write(self.style.SUCCESS(
                    f"✅ {filepath} converted to WebP ({webp_size // 1024} KB)"
                ))
            else:
                os.replace(temp_path, filepath)
                self.stdout.write(self.style.WARNING(
                    f"⚠️ {filepath} could not be fully reduced (final size: {new_size // 1024} KB)"
                ))
            break
