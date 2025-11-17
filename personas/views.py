import logging
import os
import random
from datetime import timezone

import requests
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.db.models import Prefetch
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views import View
from rest_framework import generics
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from account.authentication import GuestAndUserJWTAuthentication
from account.enum import InterestType
from account.models import GuestUser
from account.models import User
from account.permission import IsAuthenticatedUserOrGuest
from account.serializers import UserDetailSerializer
from backend import messages
from backend.decorators import has_active_subscription_and_tokens
from backend.decorators import has_active_subscription_and_tokens_for_avatar
from backend.decorators import with_geoip
from backend.pagination import CustomPagination
from chat.models import Attachment
from chat.models import Chat
from chat.serializers import ChatSerializer
from personas.enum import Character
from personas.enum import ImageGenerationStatus
from personas.enum import ImageGenerator
from personas.enum import Visibility
from personas.image_generation import start_image_generation_with_webhook
from personas.management.commands.create_avatars import BOYS_POSES, GIRLS_POSES
from personas.models import PendingImageJob
from personas.utils import DEFAULT_BACKGROUND_LIST, get_gender_from_persona_type
from personas.utils import compress_and_save_image
from personas.utils import generate_ai_prompt_sync

from .models import Avatar, PublicAvatarPhotoGeneration
from .models import AvatarLike
from .models import AvatarPhoto
from .models import AvatarTraitOption
from .models import PendingImageJob
from .models import PersonaType
from .models import TraitGroup
from .models import TraitOption
from .models import avatar_cover_upload
from .models import avatar_photo_upload
from .serializers import AvatarCreateSerializer
from .serializers import AvatarImageSerializer
from .serializers import AvatarListSerializer
from .serializers import AvatarReadSerializer
from .serializers import ChoiceSerializer
from .serializers import PendingImageJobStatusSerializer
from .serializers import PersonaTypeSerializer
from personas.enum import Status
activity_logger = logging.getLogger(__name__)

class PersonaConfigView(APIView):
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def get(self, request):
        activity_logger.info("Fetching persona configurations")
        code = request.query_params.get("code")
        option_qs = TraitOption.objects.filter(active=True).order_by("id")
        group_qs = (
            TraitGroup.objects.filter(active=True)
            .order_by("sort_order", "id")
            .prefetch_related(Prefetch("options", queryset=option_qs))
        )
        persona_qs = PersonaType.objects.filter(active=True).prefetch_related(
            Prefetch("trait_groups", queryset=group_qs)
        )

        if code:
            persona_qs = persona_qs.filter(code=code)

        data = PersonaTypeSerializer(
            persona_qs, many=True, context={"request": request}
        ).data
        activity_logger.info("Persona configurations fetched successfully")
        return Response(
            {
                "results": data,  # keep the key as you required
                "message": messages.CATEGORIES_RETRIVAL_SUCCESS,
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(with_geoip, name="dispatch")
class AvatarCreateView(APIView):
    """
    Step 2: Completes avatar creation.
    
    If preview_avatar_id provided: 
        - Updates draft avatar with remaining 6 categories + final name
        - Checks image generation status
        - Regenerates image if needed with complete prompt
        - Deducts 5 tokens on completion
    
    If no preview_avatar_id: 
        - Legacy flow (creates new avatar directly with all 13 categories)
    """
    
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]
    
    @transaction.atomic
    @has_active_subscription_and_tokens_for_avatar(min_tokens=5)
    def post(self, request):
        preview_avatar_id = request.data.get("preview_avatar_id")
        activity_logger.info("Received post request to create or complete avatar. Preview avatar ID: %s", preview_avatar_id)
        
        if preview_avatar_id:
            return self._complete_preview_avatar(request, preview_avatar_id)
        else:
            return self._create_new_avatar(request)

    # --- FIX 2: CENTRALIZED DUMMY PHOTO CREATION ---
    def _create_dummy_photos(self, avatar):
        """Creates 6 dummy photos for the given avatar if they don't already exist."""
        activity_logger.info("Checking if dummy photos exist for avatar %s", avatar.pk)
        
        if AvatarPhoto.objects.filter(avatar=avatar, is_dummy=True).count() > 0:
            activity_logger.info("Dummy photos already exist for avatar %s, skipping creation.", avatar.pk)
            return

        activity_logger.info("Creating 6 dummy photos for avatar %s", avatar.pk)
        dummy_base_static = os.path.join(settings.BASE_DIR, "static", "avatars", "dummy")
        subfolder = "girlfriend-images" if avatar.persona_type.label == "Girlfriend" else "boyfriend-images"
        dummy_dir = os.path.join(dummy_base_static, subfolder)
        dummy_relpath = f"avatars/dummy/{subfolder}"

        # Ensure the directory exists before listing
        if not os.path.isdir(dummy_dir):
            activity_logger.error("Dummy images directory not found: %s", dummy_dir)
            return

        all_images = [
            f for f in os.listdir(dummy_dir)
            if os.path.isfile(os.path.join(dummy_dir, f))
        ]
        
        # Select up to 6 unique dummy images
        selected_images = random.sample(all_images, min(6, len(all_images)))
        activity_logger.info("Selected dummy images: %s", selected_images)

        photos_to_create = []
        for img in selected_images:
            photos_to_create.append(
                AvatarPhoto(
                    avatar=avatar,
                    image=f"{dummy_relpath}/{img}",
                    is_dummy=True,
                )
            )
        
        if photos_to_create:
            AvatarPhoto.objects.bulk_create(photos_to_create)
            activity_logger.info("Created dummy photos for avatar %s", avatar.pk)

    # ----------------------------------------------------------------------
    
    def _complete_preview_avatar(self, request, preview_avatar_id):
        activity_logger.info("Processing the complete preview avatar for ID %s", preview_avatar_id)
        """
        Complete avatar creation from preview.
        Updates with remaining categories + final name, then regenerates image.
        """
        try:
            # 1. Find the existing preview avatar
            avatar = Avatar.objects.get(id=preview_avatar_id, user=request.user)
            activity_logger.info("Found preview avatar %s for user %s", preview_avatar_id, request.user)
        
        except Avatar.DoesNotExist:
            activity_logger.warning(
                "Preview avatar ID %s not found for user %s. Falling back to new avatar creation.", 
                preview_avatar_id, 
                request.user
            )
            request.data.pop("preview_avatar_id", None)
            return self._create_new_avatar(request)

        # 2. Update avatar with remaining categories + final name
        remaining_categories = request.data.get("sub_categories", [])
        final_name = request.data.get("name")
        
        if final_name:
            avatar.name = final_name
            avatar.save(update_fields=["name"])
            activity_logger.info("Updated avatar %s with final name: %s", avatar.pk, final_name)
        
        # 3. Add remaining category selections
        if remaining_categories:
            selections = []
            for payload in remaining_categories:
                opt_id = payload.get("id")
                try:
                    trait_option = TraitOption.objects.select_related("trait_group").get(id=opt_id)
                except TraitOption.DoesNotExist:
                    activity_logger.warning("Trait option %s not found for avatar %s", opt_id, avatar.pk)
                    continue
                
                # Check if this trait already exists (avoid duplicates)
                existing = AvatarTraitOption.objects.filter(
                    avatar=avatar,
                    trait_group=trait_option.trait_group
                ).exists()
                
                if not existing:
                    selections.append(
                        AvatarTraitOption(
                            avatar=avatar,
                            trait_group=trait_option.trait_group,
                            trait_option=trait_option,
                        )
                    )
            
            if selections:
                AvatarTraitOption.objects.bulk_create(selections)
                activity_logger.info("Added remaining category selections for avatar %s", avatar.pk)
        
        # 4. Refresh avatar to get all updated traits
        avatar.refresh_from_db()
        
        # 5. Check existing cover image job status
        cover_job = PendingImageJob.objects.filter(
            avatar=avatar,
            mode="avatar_preview"
        ).order_by("-created_at").first()
        
# ✅ HANDLE COMPLETED OR PENDING IMAGE JOB
        if cover_job and cover_job.status in [
            ImageGenerationStatus.COMPLETED, 
            ImageGenerationStatus.PENDING
        ]:
            if cover_job.status == ImageGenerationStatus.COMPLETED:
                activity_logger.info(
                    "Preview image already completed for avatar %s. Using existing image.", avatar.pk
                )
            else:
                activity_logger.info(
                    "Avatar %s image still generating (status: PENDING)", preview_avatar_id
                )
            
            # ✅ KEEP EXISTING COVER IMAGE - DON'T REGENERATE
            # Just activate the avatar
            avatar.status = Status.ACTIVE
            avatar.is_active = True
            avatar.save(update_fields=["status", "is_active"])
            
            # Create dummy photos
            self._create_dummy_photos(avatar)
            
            # Get remaining tokens
            remaining_tokens = (
                request.user.remaining_tokens if not isinstance(request.user, GuestUser) else None
            )
            
            avatar_data = AvatarReadSerializer(avatar, context={"request": request}).data
            avatar_data.pop("photos", None)      
                  
            activity_logger.info(
                "Avatar %s completed successfully (status: %s)", 
                preview_avatar_id, 
                cover_job.status
            )
            
            return Response({
                "status": "success",
                "message": (
                    "Avatar created successfully" 
                    if cover_job.status == ImageGenerationStatus.COMPLETED 
                    else "Avatar is still generating"
                ),
                "tokens_deducted": 5,
                "remaining_tokens": remaining_tokens,
                **avatar_data,
                "job_id": cover_job.job_id  # Return existing job ID
            }, status=status.HTTP_201_CREATED)

        # ✅ IF FAILED, REGENERATE WITH COMPLETE PROMPT
        elif cover_job and cover_job.status == ImageGenerationStatus.FAILED:
            activity_logger.warning("Avatar %s generation failed, regenerating with complete prompt", preview_avatar_id)
            
            # Generate new complete prompt with all 13 categories
            final_prompt = self._generate_avatar_prompt(avatar, request)
            
            # Create new file path
            new_cover_path = avatar_cover_upload(avatar, f"cover_{avatar.pk}_final.png")
            avatar.cover_image.name = new_cover_path
            avatar.save(update_fields=["cover_image"])
            
            # Mark old job as superseded
            cover_job.status = ImageGenerationStatus.SUPERSEDED
            cover_job.save(update_fields=["status"])
            
            # Start new generation
            new_job = start_image_generation_with_webhook(
                avatar=avatar,
                prompt=final_prompt,
                target_path=new_cover_path,
                user=request.user,
                mode="avatar_creation",
            )
            
            if not new_job:
                activity_logger.error("Failed to start new image generation for avatar %s", avatar.pk)
                return Response(
                    {"error": "Failed to start image generation"},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )
            
            return Response({
                "status": "regenerating",
                "message": "Previous generation failed. Regenerating image...",
                "job_id": new_job.job_id
            }, status=status.HTTP_202_ACCEPTED)
        
        # ✅ IF NO JOB FOUND AT ALL (SHOULDN'T HAPPEN)
        else:
            activity_logger.error("No preview job found for avatar %s", preview_avatar_id)
            return Response(
                {"error": "No preview image generation found. Please create avatar again."},
                status=status.HTTP_400_BAD_REQUEST
            )
    def _create_new_avatar(self, request):
        """Legacy flow - direct avatar creation with all 13 categories."""
        activity_logger.info("Creating new avatar (legacy flow) for user %s", request.user)
        serializer = AvatarCreateSerializer(data=request.data, context={"request": request})
        
        if not serializer.is_valid():
            activity_logger.error("Avatar creation failed for user %s. Errors: %s", request.user, serializer.errors)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        avatar = serializer.save()
        self._generate_avatar_images(avatar, request)
        
        remaining_tokens = request.user.remaining_tokens if not isinstance(request.user, GuestUser) else None
        
        avatar_data = AvatarReadSerializer(avatar, context={"request": request}).data
        avatar_data.pop("photos", None)
        
        activity_logger.info("Avatar %s created successfully", avatar.pk)
        return Response({
            "status": "success",
            "message": "Avatar created successfully",
            "tokens_deducted": 5,
            "remaining_tokens": remaining_tokens,
            **avatar_data,
        }, status=status.HTTP_201_CREATED)
    
    def _generate_avatar_prompt(self, avatar, request):
        """Generate AI prompt based on avatar's selected traits."""
        # Same prompt generation logic as before
        data = AvatarReadSerializer(avatar, context={"request": request}).data
        
        persona_type = data.get("persona_type", {}).get("label", "")
        categories = {
            c["label"]: [o["label"] for o in c.get("options", [])]
            for c in data.get("categories", [])
        }
        
        def get_trait(key):
            return ", ".join(categories.get(key, []))
        
        is_female, _ = get_gender_from_persona_type(persona_type)
        
        if is_female:
            role_desc = "beautiful woman"
            vibe = "deeply personal 'girlfriend' vibe"
            body_accent = "tastefully accentuates her curves and highlights appealing body features"
            pronoun_she = "She"
            pronoun_her = "her"
            body_specifics = "The skin should not be plastic or waxy skin and it should have slender body with big tight bosom."
            specific_traits = [
                f"in {get_trait('Hair Color')}" if get_trait('Hair Color') else "",
                f"and {get_trait('Tattoos')} visible tattoos," if get_trait('Tattoos') else "",
                f"and {get_trait('Photo Style')} style." if get_trait('Photo Style') else "",
            ]
            pose = random.choice(GIRLS_POSES)
            seductive_pose_line = f"{pronoun_she} poses with looking in front but showing {get_trait('Photo Style')} to make {pronoun_her} look more seductive and luscious."
        else:
            role_desc = "handsome man"
            vibe = "deeply personal 'boyfriend' vibe"
            body_accent = "tastefully accentuates his physique and highlights appealing body features"
            pronoun_she = "He"
            pronoun_her = "his"
            body_specifics = "The skin should not be plastic or waxy skin and it should have a lean, muscular body."
            specific_traits = [
                f"with {get_trait('Facial Hair')}," if get_trait('Facial Hair') else "",
                f"and {get_trait('Body Hair')}." if get_trait('Body Hair') else "",
                f"He has {get_trait('Abs Definition')} abs." if get_trait('Abs Definition') else "",
            ]
            pose = random.choice(BOYS_POSES)
            seductive_pose_line = f"{pronoun_she} poses with looking in front to make {pronoun_her} look more seductive and luscious."
        
        prompt_parts = [
            f"A photorealistic image of a {role_desc}",
            f"around {get_trait('Age')} years old," if get_trait('Age') else "",
            f"with {get_trait('Face Style')} facial features," if get_trait('Face Style') else "",
            f"{get_trait('Ethnicity')} ethnicity," if get_trait('Ethnicity') else "",
            f"and an {get_trait('Body Type')} body type." if get_trait('Body Type') else "",
            "The body type must be seductive and provocative.",
            f"{pronoun_she} has {get_trait('Hair')} styled hair" if get_trait('Hair') else ""
        ] + specific_traits + [
            f"wearing a {get_trait('Cloth')} outfit that {body_accent}." if get_trait('Cloth') else "",
            f"{pronoun_she} poses {get_trait('Character')}" if get_trait('Character') else "",
            f"with sexy, and alluring aura, having a playful, lustful, hot and intimate expression that evokes a {vibe}.",
            seductive_pose_line,
            "with clear and realistic details.",
            "The background is sharply focused showing authentic textures and environmental elements with less bokeh, having natural lighting, balanced exposure and true skin tone lighting.",
            body_specifics,
            "The image looks completely lifelike, natural, and enticing.",
        ]
        
        base_prompt = " ".join(part for part in prompt_parts if part).replace(" ,", ",").replace(" .", ".").strip()
        
        if is_female:
            available_poses = GIRLS_POSES.copy()
        else:
            available_poses = BOYS_POSES.copy()
        random.shuffle(available_poses)
        
        main_pose = available_poses.pop()
        prompt  = f"{base_prompt} {pronoun_she} poses {main_pose}"
        
        return prompt




    def _generate_background_variations(self, avatar, request):
        """Generate 6 background variation images."""
        activity_logger.info("Generating 6 background variations for avatar %s", avatar.pk)
        
    
    def _generate_avatar_images(self, avatar, request):
        """Generate cover + 6 variations for new avatar (legacy flow)."""
        activity_logger.info("Generating images for new avatar %s", avatar.pk)
        
        cover_image_path = avatar_cover_upload(avatar, f"cover_{avatar.pk}.png")
        avatar.cover_image.name = cover_image_path
        avatar.save(update_fields=["cover_image"])
        
        prompt = self._generate_avatar_prompt(avatar, request)
        
        start_image_generation_with_webhook(
            avatar=avatar,
            prompt=prompt,
            target_path=cover_image_path,
            user=request.user,
            mode="avatar_creation",
        )
        
        # --- FIX 2: Call the new helper method here for legacy flow ---
        self._create_dummy_photos(avatar)
        # -------------------------------------------------------------
            
            
class PartialAvatarCreateView(generics.CreateAPIView):
    """
    Step 1: Creates a draft avatar with  initial categories.
    Generates a temporary name and starts cover image generation.
    No tokens deducted at this stage.
    """
    queryset = Avatar.objects.all()
    serializer_class = AvatarCreateSerializer
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def create(self, request, *args, **kwargs):
        activity_logger.info("Partial avatar creation initiated by user: %s", request.user)
        country = getattr(request, "user_country", None)

        mutable_data = request.data.copy()
        
        # --- 🛑 CORRECTED VALIDATION FOR EXACTLY 9 CATEGORIES 🛑 ---
        # The request uses the key 'sub_categories' for the list of traits.
        trait_options = mutable_data.get('sub_categories', [])
        
        if not isinstance(trait_options, list) or len(trait_options) != 9:
            error_message = f"Validation Error: Partial avatar creation requires exactly 9 trait options (categories). {len(trait_options)} provided."
            activity_logger.warning(error_message)
            return Response(
                {"detail": error_message},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # -----------------------------------------------------------

        try:
            with transaction.atomic():
                # 1. Generate temporary name
                temp_name = f"Preview - {mutable_data.get('persona_type_id', 'Avatar')}"
                
                # 2. Override name in request data
                mutable_data['name'] = temp_name
                
                # 3. Create draft avatar
                serializer = self.get_serializer(data=mutable_data)
                serializer.is_valid(raise_exception=True)
                avatar = serializer.save(status='draft', is_active=False)
                
                avatar.country = country
                avatar.visibility = Visibility.PRIVATE
                avatar.save(update_fields=["country", "status", "visibility"])

                # 4. Refresh avatar with relationships
                avatar = get_object_or_404(
                    Avatar.objects.prefetch_related(
                        Prefetch(
                            "avatartraitoption_set",
                            queryset=AvatarTraitOption.objects.select_related("trait_group", "trait_option"),
                        )
                    ).select_related("persona_type"),
                    pk=avatar.pk,
                )

                # 5. Generate AI prompt with available traits
                prompt = self._generate_avatar_prompt(avatar, request)

                # 6. Set cover image path
                file_path = avatar_cover_upload(avatar, f"preview_cover_{avatar.pk}.png")
                avatar.cover_image.name = file_path
                avatar.save(update_fields=["cover_image"])

                activity_logger.info(f"🎨 PARTIAL AVATAR PROMPT: {prompt}") # Log the final prompt

                # 7. Start image generation
                pending_job = start_image_generation_with_webhook(
                    avatar=avatar,
                    prompt=prompt, # Pass the generated prompt to be stored in the DB
                    target_path=file_path, 
                    user=request.user,
                    mode="avatar_preview",
                )

                if not pending_job:
                    raise Exception("Failed to create a pending image job.")

                # 8. Return avatar_id and job_id
                response_data = {
                    "message": "Preview avatar created. Image generation started.",
                    "avatar_id": avatar.pk,
                    "job_id": pending_job.job_id,
                    "status": "pending",
                    "temp_name": temp_name
                }
                activity_logger.info("Partial avatar created successfully: %s", avatar.pk)
                return Response(response_data, status=status.HTTP_202_ACCEPTED)

        except Exception as e:
            activity_logger.error("Partial avatar creation failed. Error: %s", str(e), exc_info=True)
            return Response(
                {"message": "An error occurred during partial avatar creation.", "error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def _generate_avatar_prompt(self, avatar, request):
        """Generate AI prompt based on avatar's selected traits (7 categories)."""
        # Same prompt generation logic as before
        data = AvatarReadSerializer(avatar, context={"request": request}).data
        
        persona_type = data.get("persona_type", {}).get("label", "")
        categories = {
            c["label"]: [o["label"] for o in c.get("options", [])]
            for c in data.get("categories", [])
        }
        
        def get_trait(key):
            return ", ".join(categories.get(key, []))
        
        is_female, _ = get_gender_from_persona_type(persona_type)
        
        if is_female:
            role_desc = "beautiful woman"
            vibe = "deeply personal 'girlfriend' vibe"
            body_accent = "tastefully accentuates her curves and highlights appealing body features"
            pronoun_she = "She"
            pronoun_her = "her"
            body_specifics = "The skin should not be plastic or waxy skin and it should have slender body with big tight bosom."
            specific_traits = [
                f"in {get_trait('Hair Color')}" if get_trait('Hair Color') else "",
                f"and {get_trait('Tattoos')} visible tattoos," if get_trait('Tattoos') else "",
                f"and {get_trait('Photo Style')} style." if get_trait('Photo Style') else "",
            ]
            pose = random.choice(GIRLS_POSES)
            seductive_pose_line = f"{pronoun_she} poses with looking in front but showing {get_trait('Photo Style')} to make {pronoun_her} look more seductive and luscious."
        else:
            role_desc = "handsome man"
            vibe = "deeply personal 'boyfriend' vibe"
            body_accent = "tastefully accentuates his physique and highlights appealing body features"
            pronoun_she = "He"
            pronoun_her = "his"
            body_specifics = "The skin should not be plastic or waxy skin and it should have a lean, muscular body."
            specific_traits = [
                f"with {get_trait('Facial Hair')}," if get_trait('Facial Hair') else "",
                f"and {get_trait('Body Hair')}." if get_trait('Body Hair') else "",
                f"He has {get_trait('Abs Definition')} abs." if get_trait('Abs Definition') else "",
            ]
            pose = random.choice(BOYS_POSES)
            seductive_pose_line = f"{pronoun_she} poses with looking in front to make {pronoun_her} look more seductive and luscious."
        
        prompt_parts = [
            f"A photorealistic image of a {role_desc}",
            f"around {get_trait('Age')} years old," if get_trait('Age') else "",
            f"with {get_trait('Face Style')} facial features," if get_trait('Face Style') else "",
            f"{get_trait('Ethnicity')} ethnicity," if get_trait('Ethnicity') else "",
            f"and an {get_trait('Body Type')} body type." if get_trait('Body Type') else "",
            "The body type must be seductive and provocative.",
            f"{pronoun_she} has {get_trait('Hair')} styled hair" if get_trait('Hair') else ""
        ] + specific_traits + [
            f"wearing a {get_trait('Cloth')} outfit that {body_accent}." if get_trait('Cloth') else "",
            f"{pronoun_she} poses {get_trait('Character')}" if get_trait('Character') else "",
            f"with sexy, and alluring aura, having a playful, lustful, hot and intimate expression that evokes a {vibe}.",
            seductive_pose_line,
            "with clear and realistic details.",
            "The background is sharply focused showing authentic textures and environmental elements with less bokeh, having natural lighting, balanced exposure and true skin tone lighting.",
            body_specifics,
            "The image looks completely lifelike, natural, and enticing.",
        ]
        
        base_prompt = " ".join(part for part in prompt_parts if part).replace(" ,", ",").replace(" .", ".").strip()
        
        if is_female:
            available_poses = GIRLS_POSES.copy()
        else:
            available_poses = BOYS_POSES.copy()
        random.shuffle(available_poses)
        
        main_pose = available_poses.pop()
        prompt  = f"{base_prompt} {pronoun_she} poses {main_pose}"
        
        return prompt




class AvatarPreviewStatusView(APIView):
    """Check the status of preview avatar image generation."""
    
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]
    
    def get(self, request, preview_avatar_id):
        activity_logger.info("Checking preview status for avatar ID: %s", preview_avatar_id)
        
        try:
            # Allow both User and GuestUser to check their avatars
            if isinstance(request.user, GuestUser):
                avatar = Avatar.objects.filter(
                    id=preview_avatar_id,
                    guest_mappings__user=request.user
                ).first()
            else:
                avatar = Avatar.objects.filter(
                    id=preview_avatar_id,
                    user=request.user
                ).first()
            
            if not avatar:
                return Response(
                    {"error": "Preview avatar not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
        except Avatar.DoesNotExist:
            return Response(
                {"error": "Preview avatar not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Get the latest job for this preview
        job = PendingImageJob.objects.filter(
            avatar=avatar,
            mode="avatar_preview"
        ).order_by("-created_at").first()
        
        if not job:
            return Response(
                {"error": "No image generation job found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        response_data = {
            "status": job.status.lower(),
            "job_id": job.job_id,
            "avatar_id": avatar.id,
            "avatar_name": avatar.name
        }
        
        if job.status == ImageGenerationStatus.COMPLETED:
            response_data["message"] = "Image generated successfully"
            response_data["image_url"] = request.build_absolute_uri(avatar.cover_image.url) if avatar.cover_image else None
        elif job.status == ImageGenerationStatus.PENDING:
            response_data["message"] = "Image generation in progress..."
        elif job.status == ImageGenerationStatus.FAILED:
            response_data["message"] = "Image generation failed"
            response_data["error"] = job.error
        
        activity_logger.info("Preview status for avatar %s: %s", preview_avatar_id, job.status)
        return Response(response_data, status=status.HTTP_200_OK)



class AvatarBaseListMixin:
    queryset = (
        Avatar.objects.select_related("persona_type", "voice_option")
        .prefetch_related(
            "photos",
            Prefetch(
                "avatartraitoption_set",
                queryset=AvatarTraitOption.objects.select_related(
                    "trait_group", "trait_option"
                ),
            ),
        )
        .order_by("-created_at")
    )
    serializer_class = AvatarListSerializer
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]


class AvatarListView(AvatarBaseListMixin, generics.ListAPIView):
    pagination_class = CustomPagination

    def get_queryset(self):
        user = self.request.user
        qs = super().queryset

        if not isinstance(user, GuestUser):
            return qs.filter(user=user, visibility=Visibility.PRIVATE)

        device_id = getattr(user, "device_id", None)
        if not device_id:
            return qs.none()

        return qs.filter(
            guest_mappings__user__device_id=device_id,
            visibility=Visibility.PRIVATE,
        )

    def list(self, request, *args, **kwargs):
        avatars = self.get_queryset()
        paginator = self.pagination_class()
        paginated_page = paginator.paginate_queryset(avatars, request)

        paginated_list = list(paginated_page)
        random.shuffle(paginated_list)

        serializer = self.get_serializer(paginated_list, many=True, context={"request": request})
        response = paginator.get_paginated_response(serializer.data)
        response.data["message"] = messages.AVATAR_LIST_SUCCESS
        return response

class BaseAvatarListView(AvatarBaseListMixin, generics.ListAPIView):
    pagination_class = CustomPagination

    def list(self, request, *args, **kwargs):
        avatars = self.get_queryset()
        paginator = self.pagination_class()
        paginated_page = paginator.paginate_queryset(avatars, request)

        paginated_list = list(paginated_page)
        random.shuffle(paginated_list)

        serializer = self.get_serializer(paginated_list, many=True, context={"request": request})
        data = serializer.data

        # 🔄 Extract dummy image replacement into helper
        self._apply_dummy_images(request, paginated_list, data)

        response = paginator.get_paginated_response(data)
        response.data["message"] = messages.AVATAR_LIST_SUCCESS
        return response

    def _apply_dummy_images(self, request, queryset, data):
        user_setting = getattr(request.user, "setting", None)
        free_public_avatars = getattr(user_setting, "free_public_avatars", False)
        dummy_base = os.path.join(settings.STATICFILES_DIRS[0], "avatars", "dummy")

        if not getattr(request.user, "isCurrentlyEnabledSubscription", False) and not free_public_avatars:
            for avatar_obj, avatar_data in zip(queryset, data):
                if avatar_obj.persona_type.label == "Girlfriend":
                    dummy_dir = os.path.join(dummy_base, "girlfriend-images")
                    dummy_url_prefix = f"{settings.STATIC_URL}avatars/dummy/girlfriend-images/"
                else:
                    dummy_dir = os.path.join(dummy_base, "boyfriend-images")
                    dummy_url_prefix = f"{settings.STATIC_URL}avatars/dummy/boyfriend-images/"

                dummy_files = [
                    request.build_absolute_uri(f"{dummy_url_prefix}{f}")
                    for f in os.listdir(dummy_dir)
                    if f.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic"))
                ]

                if dummy_files:
                    if not avatar_obj.dummy_image_data:
                        selected = random.sample(dummy_files, min(7, len(dummy_files)))
                        avatar_obj.dummy_image_data = {
                            "cover_image": selected[0],
                            "photos": selected[1:7],
                        }
                        avatar_obj.save(update_fields=["dummy_image_data"])

                    avatar_data["cover_image"] = avatar_obj.dummy_image_data.get("cover_image")

class GlobalAvatarListView(BaseAvatarListView):
    def get_queryset(self):
        activity_logger.info("Fetching global public avatars")
        qs = super().get_queryset().filter(visibility=Visibility.PUBLIC, is_active=True)
        
        user = self.request.user
        if isinstance(user, (User, GuestUser)):
            if user.is_interested == InterestType.MALE:
                qs = qs.filter(persona_type__code='boyfriend')
            elif user.is_interested == InterestType.FEMALE:
                qs = qs.filter(persona_type__code='girlfriend')
            elif user.is_interested == InterestType.BOTH:
                qs = qs.filter(persona_type__code__in=['boyfriend', 'girlfriend'])
            else:
                qs = qs.none()
        else:
            qs = qs.none()
        
        return qs
    


class UserLikedAvatarListView(BaseAvatarListView):
    def get_queryset(self):
        activity_logger.info("Fetching user liked avatars")

        user = self.request.user

        if not isinstance(user, User) or not user.is_authenticated:
            activity_logger.warning("Guest user attempted to access liked avatars: %s", getattr(user, "id", None))
            return (Avatar.objects.none())

        return (
            Avatar.objects.filter(
                visibility=Visibility.PUBLIC,
                liked_by_users__user=user,
                liked_by_users__deleted_at__isnull=True

            ).distinct()
        )
    
class AvatarDetailView(APIView):
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def get(self, request, pk):
        activity_logger.info("Fetching avatar details for ID: %s", pk)
        qs = Avatar.objects.select_related(
            "persona_type", "voice_option"
        ).prefetch_related(
            "photos",
            Prefetch(
                "avatartraitoption_set",
                queryset=AvatarTraitOption.objects.select_related(
                    "trait_group", "trait_option"
                ),
            ),
        )

        avatar = get_object_or_404(qs, pk=pk)

        # 🔒 Visibility check
        if avatar.visibility != Visibility.PUBLIC:
            user = request.user
            is_owner = (
                isinstance(user, GuestUser) and avatar.guest_mappings.filter(user=user).exists()
            ) or (avatar.user == user)

            if not is_owner:
                activity_logger.warning("Permission denied for user %s on avatar ID: %s", request.user, pk)
                return Response(
                    {"message": messages.AVATAR_PERMISSION_DENIED},
                    status=status.HTTP_403_FORBIDDEN,
                )

        data = AvatarReadSerializer(avatar, context={"request": request}).data

        # ✅ Dummy replacement if no subscription
        # Get setting safely
        user_setting = getattr(request.user, "setting", None)
        free_public_avatars = getattr(user_setting, "free_public_avatars", False)
        
        is_guest_user = isinstance(request.user, GuestUser)


        if (
                avatar.visibility == Visibility.PUBLIC
                and not is_guest_user
                and not getattr(request.user, "isCurrentlyEnabledSubscription", False)
                and not free_public_avatars
            ):
            activity_logger.info("User has no active subscription, applying dummy images for avatar ID: %s", avatar.pk)
            dummy_base = os.path.join(settings.STATICFILES_DIRS[0], "avatars", "dummy")

            print(avatar.persona_type)
            # Select persona-specific folder
            if avatar.persona_type.label == "Girlfriend":
                activity_logger.info("Avatar is Girlfriend, using Girlfriend images for ID: %s", avatar.pk)
                dummy_dir = os.path.join(dummy_base, "girlfriend-images")
                dummy_url_prefix = f"{settings.STATIC_URL}avatars/dummy/girlfriend-images/"
            else:
                activity_logger.info("Avatar is not Girlfriend, using Boyfriend images for ID: %s", avatar.pk)
                dummy_dir = os.path.join(dummy_base, "boyfriend-images")
                dummy_url_prefix = f"{settings.STATIC_URL}avatars/dummy/boyfriend-images/"

            # Collect files
            dummy_files = [
                request.build_absolute_uri(f"{dummy_url_prefix}{f}")
                for f in os.listdir(dummy_dir)
                if f.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic"))
            ]

            if dummy_files:
                if not avatar.dummy_image_data:
                    activity_logger.info("Assigning new dummy images for avatar ID: %s", avatar.pk)
                    selected = random.sample(dummy_files, min(7, len(dummy_files)))
                    cover = selected[0]
                    photos = selected[1:7]  # up to 6

                    avatar.dummy_image_data = {
                        "cover_image": cover,
                        "photos": photos,
                    }
                    avatar.save(update_fields=["dummy_image_data"])
                    activity_logger.info("Dummy images assigned and saved for avatar ID: %s", avatar.pk)
                # Use stored values
                data["cover_image"] = avatar.dummy_image_data.get("cover_image")
                if avatar.dummy_image_data.get("photos"):
                    activity_logger.info("Applying dummy photos for avatar ID: %s", avatar.pk)
                    data["photos"] = [
                        {"image": url, "is_dummy": True, "status": None} for url in avatar.dummy_image_data["photos"]
          
                    ]
                    activity_logger.info("Dummy photos applied for avatar ID: %s", avatar.pk)

        # inside your serializer method
        users = User.objects.filter(liked_avatars__avatar=avatar).distinct()
        data["liked_by_users"] = UserDetailSerializer(users, many=True, context={"request": request}).data

        activity_logger.info("Avatar details fetched successfully for ID: %s", pk)
        return Response(
            {"message": messages.AVATAR_RETRIEVE_SUCCESS, **data},
            status=status.HTTP_200_OK,
        )
  
class CharacterListView(APIView):
    """
    GET characters/
    Returns a list of all Character enums with their values and human labels.
    """

    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def get(self, request):
        choices = [
            {"value": choice.value, "label": choice.label} for choice in Character
        ]
        serializer = ChoiceSerializer(choices, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class ImageGeneratorListView(APIView):
    """
    GET /image-generators/
    Returns a list of all Avatar.ImageGenerator enums with their values and human labels.
    """

    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def get(self, request):
        choices = [
            {"value": choice.value, "label": choice.label} for choice in ImageGenerator
        ]
        serializer = ChoiceSerializer(choices, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

class ImageGenerationBackGroundPropmtListAPI(APIView):
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def get(self, request):
        return Response(DEFAULT_BACKGROUND_LIST, status=status.HTTP_200_OK)


class GenerateSingleAvatarImageView(APIView):
    permission_classes = [IsAuthenticated]

    @has_active_subscription_and_tokens(min_tokens=2)
    def post(self, request, avatar_id, photo_id):
        activity_logger.info("Generating single avatar image for avatar ID: %s, photo ID: %s", avatar_id, photo_id)
        # 1. Get avatar
        avatar = get_object_or_404(Avatar, pk=avatar_id)

        # Validation: Check if avatar belongs to the user
        activity_logger.info("Validating ownership for user: %s", request.user)
        if avatar.user != request.user:
            request.user.update_used_tokens(-2)
            return Response(
                {"message": messages.AVATAR_GENERATION_PERMISSION_DENIED},
                status=status.HTTP_403_FORBIDDEN
            )

        # Validation: Check if photo_id is provided and exists
        activity_logger.info("Validating photo ID: %s for avatar ID: %s", photo_id, avatar_id)
        if not photo_id:
            request.user.update_used_tokens(-2)
            return Response(
                {"message": messages.PHOTO_ID_REQUIRED},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Check if the specified photo exists and belongs to this avatar
        try:
            activity_logger.info("Fetching target photo ID: %s for avatar ID: %s", photo_id, avatar_id)
            target_photo = avatar.photos.get(id=photo_id)
        except AvatarPhoto.DoesNotExist:
            request.user.update_used_tokens(-2)
            activity_logger.warning("Photo ID: %s not found for avatar ID: %s", photo_id, avatar_id)
            return Response(
                {"message": messages.PHOTO_NOT_FOUND},
                status=status.HTTP_404_NOT_FOUND
            )

        # Validation: Only allow generation for dummy photos
        if not target_photo.is_dummy:
            request.user.update_used_tokens(-2)
            activity_logger.warning("Photo ID: %s is not a placeholder for avatar ID: %s", photo_id, avatar_id)
            return Response(
                {"message": messages.PHOTO_GENERATION_PLACEHOLDER_ONLY},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Count total photos and dummy photos
        total_photos = avatar.photos.count()
        dummy_photos_count = avatar.photos.filter(is_dummy=True).count()
        real_photos_count = total_photos - dummy_photos_count

        # Validation: Block if trying to exceed 6 total photos
        if total_photos >= 6 and dummy_photos_count == 0:
            request.user.update_used_tokens(-2)
            activity_logger.warning("Maximum photos exceeded for avatar ID: %s", avatar_id)
            return Response(
                {"message": messages.MAX_PHOTOS_EXCEEDED},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validation: Block if no dummy photos available for generation
        if dummy_photos_count == 0:
            request.user.update_used_tokens(-2)
            activity_logger.warning("No placeholder photos available for avatar ID: %s", avatar_id)
            return Response(
                {"message": messages.NO_PLACEHOLDER_PHOTOS},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 2. Build base prompt (same structure as management command)
        activity_logger.info("Building prompt for avatar ID: %s", avatar_id)
        data = AvatarReadSerializer(avatar, context={"request": request}).data
        persona_type = data.get("persona_type", {}).get("label", "")
        categories = {
            c["label"]: [o["label"] for o in c.get("options", [])]
            for c in data.get("categories", [])
        }

        # Determine gender description
        is_female, gender_desc = get_gender_from_persona_type(persona_type)

        # Helper to safely get trait values
        def get_trait(key):
            return ", ".join(categories.get(key, []))

        # Define gender-specific terms
        if is_female:
            role_desc = "beautiful woman"
            vibe = "deeply personal 'girlfriend' vibe"
            body_accent = "tastefully accentuates her curves and highlights appealing body features and it should be revealing the body parts that makes horny"
            pronoun_she = "She"
            pronoun_her = "her"
            body_specifics = "The skin should not be plastic or waxy skin and it should have slender body with big tight bosom."
        else:
            role_desc = "handsome man"
            vibe = "deeply personal 'boyfriend' vibe"
            body_accent = "tastefully accentuates his physique and highlights appealing body features and it should be revealing the body parts that makes him look hot"
            pronoun_she = "He"
            pronoun_her = "his"
            body_specifics = "The skin should not be plastic or waxy skin and it should have a lean, muscular body."

        # Build gender-specific prompt parts
        if is_female:
            specific_traits = [
                f"in {get_trait('Hair Color')}" if get_trait('Hair Color') else "",
                f"and {get_trait('Tattoos')} visible tattoos," if get_trait('Tattoos') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front but showing {get_trait('Photo Style')} to make {pronoun_her} look more seductive and luscious."
        else:
            specific_traits = [
                f"with {get_trait('Facial Hair')}," if get_trait('Facial Hair') else "",
                f"and {get_trait('Body Hair')}." if get_trait('Body Hair') else "",
                f"He has {get_trait('Abs Definition')} abs." if get_trait('Abs Definition') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front to make {pronoun_her} look more seductive and luscious."

        # Build the base prompt
        prompt_parts = [
            f"A photorealistic image of a {role_desc}",
            f"around {get_trait('Age')} years old," if get_trait('Age') else "",
            f"with {get_trait('Face Style')} facial features," if get_trait('Face Style') else "",
            f"{get_trait('Ethnicity')} ethnicity," if get_trait('Ethnicity') else "",
            f"and an {get_trait('Body Type')} body type." if get_trait('Body Type') else "",
            "The body type must be seductive and provocative.",
            f"{pronoun_she} has {get_trait('Hair')} styled hair" if get_trait('Hair') else ""
        ] + specific_traits + [
            f"wearing a {get_trait('Cloth')} outfit that {body_accent}." if get_trait('Cloth') else "",
            f"{pronoun_she} poses {get_trait('Character')}" if get_trait('Character') else "",
            f"with sexy, and alluring aura, having a playful, lustful, hot and intimate expression that evokes a {vibe}.",
            seductive_pose_line,
            "with clear and realistic details.",
            "The background is sharply focused showing authentic textures and environmental elements with less bokeh, having natural lighting, balanced exposure and true skin tone lighting.",
            body_specifics,
            "The image looks completely lifelike, natural, and enticing."
        ]

        # Join the parts into a single base prompt
        base_prompt = " ".join(part for part in prompt_parts if part).replace(" ,", ",").replace(" .", ".").strip()

        # 3. Select a random unique pose
        activity_logger.info("Selecting pose for avatar ID: %s", avatar_id)
        if is_female:
            selected_pose = random.choice(GIRLS_POSES)
        else:
            selected_pose = random.choice(BOYS_POSES)

        # Build final prompt with pose
        final_prompt = f"{base_prompt} {pronoun_she} poses {selected_pose}"
        
        activity_logger.info("Final prompt for avatar ID %s: %s", avatar_id, final_prompt)
        print(f"Generated prompt: {final_prompt}")

        # 4. Create file path
        activity_logger.info("Creating file path for new image of avatar ID: %s", avatar_id)
        file_path = avatar_photo_upload(
            AvatarPhoto(avatar=avatar),
            f"variation_{avatar.pk}_extra.png"
        )

        # 5. Update the specific dummy photo
        activity_logger.info("Updating target photo ID: %s for avatar ID: %s", photo_id, avatar_id)
        target_photo.image = file_path
        target_photo.is_dummy = False
        target_photo.background = selected_pose  # Store the selected pose instead of background
        target_photo.save(update_fields=["image", "is_dummy", "background"])
        avatar_photo = target_photo

        # 6. Start async image generation (no prompt optimization needed)
        activity_logger.info("Starting image generation for avatar ID: %s, photo ID: %s", avatar_id, photo_id)
        start_image_generation_with_webhook(
            avatar=avatar,
            prompt=final_prompt,
            target_path=file_path,
            user=request.user,
            mode="image_generation" 
        )

        # 7. Return the updated photo data
        activity_logger.info("Image generation initiated successfully for avatar ID: %s, photo ID: %s", avatar_id, photo_id)
        return Response(
            AvatarImageSerializer(avatar_photo, context={"request": request}).data,
            status=status.HTTP_201_CREATED
        )


class GenerateSingleAvatarImageFreeView(APIView):
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def post(self, request, avatar_id, photo_id):
        activity_logger.info("FREE: Generating image for avatar %s, photo %s", avatar_id, photo_id)

        avatar = get_object_or_404(Avatar, pk=avatar_id)

        # ✅ Check if photo exists first
        try:
            target_photo = avatar.photos.get(id=photo_id)
        except AvatarPhoto.DoesNotExist:
            activity_logger.warning("FREE: Photo %s not found for avatar %s", photo_id, avatar_id)
            return Response(
                {"message": messages.PHOTO_NOT_FOUND},
                status=status.HTTP_404_NOT_FOUND
            )

        # 🔵 PUBLIC AVATAR LOGIC
        if avatar.visibility == Visibility.PUBLIC:
            activity_logger.info("FREE: Avatar %s is public, checking generation history", avatar_id)

            is_guest = isinstance(request.user, GuestUser)

            # ✅ Check if user already generated this photo
            if is_guest:
                existing_generation = PublicAvatarPhotoGeneration.objects.filter(
                    avatar_photo=target_photo,
                    guest_user=request.user
                ).first()
            else:
                existing_generation = PublicAvatarPhotoGeneration.objects.filter(
                    avatar_photo=target_photo,
                    user=request.user
                ).first()

            if existing_generation:
                activity_logger.info("FREE: User already unlocked photo %s", photo_id)
                return Response(
                    AvatarImageSerializer(target_photo, context={"request": request}).data,
                    status=status.HTTP_200_OK
                )

            # ✅ Validate: Can only unlock dummy (blurred) photos
            # Need to check if this photo would be shown as dummy to this user
            if is_guest:
                generated_photo_ids = set(
                    PublicAvatarPhotoGeneration.objects.filter(
                        avatar_photo__avatar=avatar,
                        guest_user=request.user
                    ).values_list('avatar_photo_id', flat=True)
                )
            else:
                generated_photo_ids = set(
                    PublicAvatarPhotoGeneration.objects.filter(
                        avatar_photo__avatar=avatar,
                        user=request.user
                    ).values_list('avatar_photo_id', flat=True)
                )

            # Check if this photo is currently blurred for the user (applying 3/3 rule)
            all_photos = list(avatar.photos.all().order_by('id'))
            real_count = 0
            is_photo_blurred = False

            for photo in all_photos:
                if not photo.is_dummy:
                    if photo.id == target_photo.id:
                        # Check if THIS photo should be blurred
                        if photo.id not in generated_photo_ids:
                            if real_count >= 3:
                                is_photo_blurred = True
                                break
                    else:
                        # Count other photos
                        if photo.id in generated_photo_ids or real_count < 3:
                            real_count += 1

            # ❌ User trying to unlock an already-visible photo
            if not is_photo_blurred:
                activity_logger.warning("FREE: User trying to unlock non-blurred photo %s", photo_id)
                return Response(
                    {"message": "This photo is already visible to you"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # ✅ Create generation entry to unlock the photo
            activity_logger.info("FREE: Creating generation entry for photo %s", photo_id)
            if is_guest:
                PublicAvatarPhotoGeneration.objects.create(
                    avatar_photo=target_photo,
                    guest_user=request.user
                )
            else:
                PublicAvatarPhotoGeneration.objects.create(
                    avatar_photo=target_photo,
                    user=request.user
                )

            # Return the existing photo (no actual generation for public avatars)
            activity_logger.info("FREE: Returning existing image for public avatar photo %s", photo_id)
            return Response(
                AvatarImageSerializer(target_photo, context={"request": request}).data,
                status=status.HTTP_200_OK
            )

        # 🔵 EXISTING LOGIC: For PRIVATE avatars, continue with actual image generation
        # Validation: Check if avatar belongs to the user
        activity_logger.info("Validating ownership for user: %s", request.user)
        
        # Check if the specified photo exists and belongs to this avatar
        try:
            activity_logger.info("Fetching target photo ID: %s for avatar ID: %s", photo_id, avatar_id)
            target_photo = avatar.photos.get(id=photo_id)
        except AvatarPhoto.DoesNotExist:
            activity_logger.warning("Photo ID: %s not found for avatar ID: %s", photo_id, avatar_id)
            return Response(
                {"message": messages.PHOTO_NOT_FOUND},
                status=status.HTTP_404_NOT_FOUND
            )

        # Validation: Only allow generation for dummy photos
        if not target_photo.is_dummy:
            activity_logger.warning("Photo ID: %s is not a placeholder for avatar ID: %s", photo_id, avatar_id)
            return Response(
                {"message": messages.PHOTO_GENERATION_PLACEHOLDER_ONLY},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Count total photos and dummy photos
        total_photos = avatar.photos.count()
        dummy_photos_count = avatar.photos.filter(is_dummy=True).count()
        real_photos_count = total_photos - dummy_photos_count

        # Validation: Block if trying to exceed 6 total photos
        if total_photos >= 6 and dummy_photos_count == 0:
            activity_logger.warning("Maximum photos exceeded for avatar ID: %s", avatar_id)
            return Response(
                {"message": messages.MAX_PHOTOS_EXCEEDED},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Validation: Block if no dummy photos available for generation
        if dummy_photos_count == 0:
            activity_logger.warning("No placeholder photos available for avatar ID: %s", avatar_id)
            return Response(
                {"message": messages.NO_PLACEHOLDER_PHOTOS},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 2. Build base prompt 
        activity_logger.info("Building prompt for avatar ID: %s", avatar_id)
        data = AvatarReadSerializer(avatar, context={"request": request}).data
        persona_type = data.get("persona_type", {}).get("label", "")
        categories = {
            c["label"]: [o["label"] for o in c.get("options", [])]
            for c in data.get("categories", [])
        }

        # Determine gender description
        is_female, gender_desc = get_gender_from_persona_type(persona_type)

        # Helper to safely get trait values
        def get_trait(key):
            return ", ".join(categories.get(key, []))

        # Define gender-specific terms
        if is_female:
            role_desc = "beautiful woman"
            vibe = "deeply personal 'girlfriend' vibe"
            body_accent = "tastefully accentuates her curves and highlights appealing body features and it should be revealing the body parts that makes horny"
            pronoun_she = "She"
            pronoun_her = "her"
            body_specifics = "The skin should not be plastic or waxy skin and it should have slender body with big tight bosom."
        else:
            role_desc = "handsome man"
            vibe = "deeply personal 'boyfriend' vibe"
            body_accent = "tastefully accentuates his physique and highlights appealing body features and it should be revealing the body parts that makes him look hot"
            pronoun_she = "He"
            pronoun_her = "his"
            body_specifics = "The skin should not be plastic or waxy skin and it should have a lean, muscular body."

        # Build gender-specific prompt parts
        if is_female:
            specific_traits = [
                f"in {get_trait('Hair Color')}" if get_trait('Hair Color') else "",
                f"and {get_trait('Tattoos')} visible tattoos," if get_trait('Tattoos') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front but showing {get_trait('Photo Style')} to make {pronoun_her} look more seductive and luscious."
        else:
            specific_traits = [
                f"with {get_trait('Facial Hair')}," if get_trait('Facial Hair') else "",
                f"and {get_trait('Body Hair')}." if get_trait('Body Hair') else "",
                f"He has {get_trait('Abs Definition')} abs." if get_trait('Abs Definition') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front to make {pronoun_her} look more seductive and luscious."

        # Build the base prompt
        prompt_parts = [
            f"A photorealistic image of a {role_desc}",
            f"around {get_trait('Age')} years old," if get_trait('Age') else "",
            f"with {get_trait('Face Style')} facial features," if get_trait('Face Style') else "",
            f"{get_trait('Ethnicity')} ethnicity," if get_trait('Ethnicity') else "",
            f"and an {get_trait('Body Type')} body type." if get_trait('Body Type') else "",
            "The body type must be seductive and provocative.",
            f"{pronoun_she} has {get_trait('Hair')} styled hair" if get_trait('Hair') else ""
        ] + specific_traits + [
            f"wearing a {get_trait('Cloth')} outfit that {body_accent}." if get_trait('Cloth') else "",
            f"{pronoun_she} poses {get_trait('Character')}" if get_trait('Character') else "",
            f"with sexy, and alluring aura, having a playful, lustful, hot and intimate expression that evokes a {vibe}.",
            seductive_pose_line,
            "with clear and realistic details.",
            "The background is sharply focused showing authentic textures and environmental elements with less bokeh, having natural lighting, balanced exposure and true skin tone lighting.",
            body_specifics,
            "The image looks completely lifelike, natural, and enticing."
        ]

        # Join the parts into a single base prompt
        base_prompt = " ".join(part for part in prompt_parts if part).replace(" ,", ",").replace(" .", ".").strip()

        # 3. Select a random unique pose
        activity_logger.info("Selecting pose for FREE avatar ID: %s", avatar_id)
        if is_female:
            selected_pose = random.choice(GIRLS_POSES)
        else:
            selected_pose = random.choice(BOYS_POSES)

        # Build final prompt with pose
        final_prompt = f"{base_prompt} {pronoun_she} poses {selected_pose}"
        
        activity_logger.info("Final FREE prompt for avatar ID %s: %s", avatar_id, final_prompt)
        print(f"Generated FREE prompt: {final_prompt}")

        # 4. Create file path
        activity_logger.info("Creating file path for new image of avatar ID: %s", avatar_id)
        file_path = avatar_photo_upload(
            AvatarPhoto(avatar=avatar),
            f"variation_{avatar.pk}_extra.png"
        )

        # 5. Update the specific dummy photo (we already validated it exists and is dummy)
        activity_logger.info("Updating target photo ID: %s for avatar ID: %s", photo_id, avatar_id)
        target_photo.image = file_path
        target_photo.is_dummy = False
        target_photo.background = selected_pose  # Store the selected pose
        target_photo.save(update_fields=["image", "is_dummy", "background"])
        avatar_photo = target_photo

        # 6. Start async image generation (no prompt optimization needed)
        activity_logger.info("Starting FREE image generation for avatar ID: %s, photo ID: %s", avatar_id, photo_id)
        start_image_generation_with_webhook(
            avatar=avatar,
            prompt=final_prompt,
            target_path=file_path,
            user=request.user,
            mode="image_generation" 
        )

        # 7. Return the updated photo data
        activity_logger.info("Image generation initiated successfully for avatar ID: %s, photo ID: %s", avatar_id, photo_id)
        return Response(
            AvatarImageSerializer(avatar_photo, context={"request": request}).data,
            status=status.HTTP_201_CREATED
        )

class ImageCallbackAPIView(APIView):
    """
    Provider calls this URL when an image job finishes (success or failure).
    """

    permission_classes = []
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        activity_logger.info("Received image generation callback")
        payload = getattr(request, "data", {}) or {}
        activity_logger.info("Image callback payload=%s", payload)

        job_id = payload.get("job_id")
        if not job_id:
            activity_logger.warning("Webhook received with missing job_id")
            return JsonResponse({"detail": "Missing job_id"}, status=400)

        # Try to load job
        try:
            job = PendingImageJob.objects.select_related("user", "avatar_photo").get(job_id=job_id)
        except PendingImageJob.DoesNotExist:
            activity_logger.warning("Webhook received for unknown job_id=%s", job_id)
            return JsonResponse({"detail": "Unknown job"}, status=200)

        # Idempotency
        if job.status in (ImageGenerationStatus.COMPLETED, ImageGenerationStatus.FAILED):
            activity_logger.info("Job %s already processed with status=%s", job_id, job.status)
            return JsonResponse({"detail": f"Already {job.status}"}, status=200)

        status_str = payload.get("status")
        image_url = payload.get("image_url")

        # --------------------
        # COMPLETED
        # --------------------
        if status_str in ("completed", "COMPLETED"):
            try:
                if not image_url:
                    # If provider doesn't give direct image_url, fetch manually
                    image_url = f"{settings.IMAGE_GENERATION_API_URL}/image/{job_id}"
                    resp = requests.get(image_url, timeout=20)
                    resp.raise_for_status()
                    
                    final_url = compress_and_save_image(resp.content, job.file_path, max_size=(1080, 1080), quality=100)
                else:
                    # If provider already gave an image URL, use it directly
                    final_url = image_url

                job.status = ImageGenerationStatus.COMPLETED
                job.error = None
                job.save(update_fields=["status", "error", "updated_at"])

                # --- handle different modes ---
                if job.mode == "chat_message":
                    self._handle_chat_image_completion(job, final_url)
                elif job.mode == "image_generation":
                    self._handle_websocket_image_completion(job, final_url)

                activity_logger.info("Job %s completed successfully", job_id)
                return JsonResponse({"detail": "ok"}, status=200)

            except Exception as e:
                activity_logger.exception("Failed fetching/storing image for job=%s", job_id)
                job.status = ImageGenerationStatus.FAILED
                job.error = str(e)
                job.save(update_fields=["status", "error", "updated_at"])
                
                # Handle failure for different modes
                if job.mode == "chat_message":
                    self._handle_chat_image_failure(job)
                elif job.mode == "image_generation":  # ADD THIS
                    self._handle_websocket_image_failure(job)
                
                activity_logger.info("Job %s marked FAILED due to image fetch error", job_id)
                return JsonResponse({"detail": "Image fetch failed"}, status=400)

        # --------------------
        # FAILED
        # --------------------
        elif status_str in ("failed", "FAILED"):
            job.status = ImageGenerationStatus.FAILED
            job.error = payload.get("error") or "Unknown error"
            job.save(update_fields=["status", "error", "updated_at"])

            if job.mode == "chat_message":
                self._handle_chat_image_failure(job)
            elif job.mode == "image_generation":  # ADD THIS
                self._handle_websocket_image_failure(job)

            # refund tokens if needed
            if job.mode in ("image_generation", "chat_message") and job.user:  # UPDATED
                try:
                    job.user.update_used_tokens(-2)
                except Exception:
                    activity_logger.exception("Token refund failed for user=%s (job=%s)", job.user, job_id)

            activity_logger.info("Job %s marked FAILED: %s", job_id, job.error)
            return JsonResponse({"detail": "noted"}, status=200)

        # --------------------
        # INVALID STATUS
        # --------------------
        else:
            activity_logger.warning("Invalid status for job=%s: %s", job_id, status_str)
            return JsonResponse({"detail": "Invalid status"}, status=400)

    # -----------------------------
    # HELPER METHODS
    # -----------------------------
    def _handle_chat_image_completion(self, job, image_url):
        """Update chat message attachments + notify via WS."""
        try:
            attachment = Attachment.objects.filter(file=job.file_path).first()
            if not attachment:
                activity_logger.error("No attachment found for job=%s", job.job_id)
                return

            message = attachment.message
            if not message:
                activity_logger.error("No message linked to attachment job=%s", job.job_id)
                return

            channel_layer = get_channel_layer()
            chat_id = str(message.chat.chat_id)
            async_to_sync(channel_layer.group_send)(
                f"chat_{chat_id}",
                {
                    "type": "handle_image_generation_complete",
                    "message_id": str(message.id),
                    "attachment_url": f"{settings.BE_DOMAIN}{image_url}",
                    "status": "completed",
                    "is_dummy": "static/" in attachment.file.name,
                    "human_message": None,
                    "attachment_id": str(attachment.id),
                    "human_message_timestamp": message.human_message_timestamp.isoformat(),
                    "avatar_message_timestamp": message.avatar_message_timestamp.isoformat(),

                }
            )
            activity_logger.info("Chat image completed for message=%s", message.id)
        except Exception as e:
            activity_logger.exception("Error in _handle_chat_image_completion: %s", e)

    # ADD THESE NEW METHODS FOR WEBSOCKET HANDLING
    def _handle_websocket_image_completion(self, job, image_url):
        """Handle completion for image_generation mode."""
        try:
            # Update avatar photo if linked
            if job.avatar_photo:
                activity_logger.info("Avatar photo updated for websocket job=%s", job.job_id)

            # Send WebSocket update to ImageGenerationConsumer
            if job.user:
                channel_layer = get_channel_layer()
                user_group_name = f"user_images_{job.user.id}"
                
                async_to_sync(channel_layer.group_send)(
                    user_group_name,
                    {
                        "type": "image_generation_update",  # This calls image_generation_update method
                        "job_id": job.job_id,
                        "image_id": job.avatar_photo.id if job.avatar_photo else None,
                        "status": "completed",
                        "is_dummy": job.avatar_photo.is_dummy if job.avatar_photo else None,
                        "image_url": f"{settings.BE_DOMAIN}{image_url}",  # Full URL
                        "error_message": None,
                    }
                )
                activity_logger.info("Websocket image completion sent for job=%s to group=%s", job.job_id, user_group_name)
            else:
                activity_logger.error("No user found for websocket job=%s", job.job_id)
                
        except Exception as e:
            activity_logger.exception("Error in _handle_websocket_image_completion: %s", e)

    def _handle_websocket_image_failure(self, job):
        """Handle failure for image_generation mode."""
        try:
            if job.user:
                channel_layer = get_channel_layer()
                user_group_name = f"user_images_{job.user.id}"
                
                async_to_sync(channel_layer.group_send)(
                    user_group_name,
                    {
                        "type": "image_generation_update",
                        "job_id": job.job_id,
                        "status": "failed",
                        "image_url": None,
                        "image_id": job.avatar_photo.id if job.avatar_photo else None,
                        "is_dummy": job.avatar_photo.is_dummy if job.avatar_photo else None,    
                        "error_message": job.error or "Image generation failed",
                    }
                )
                activity_logger.info("Websocket image failure sent for job=%s", job.job_id)
            else:
                activity_logger.error("No user found for failed websocket job=%s", job.job_id)
                
        except Exception as e:
            activity_logger.exception("Error in _handle_websocket_image_failure: %s", e)

    def _handle_chat_image_failure(self, job):
        """Notify frontend about failure via WS."""
        try:
            attachment = Attachment.objects.filter(file=job.file_path).first()
            if attachment and attachment.message:
                message = attachment.message
                chat_id = str(message.chat.chat_id)
                channel_layer = get_channel_layer()
                async_to_sync(channel_layer.group_send)(
                    f"chat_{chat_id}",
                    {
                        "type": "handle_image_generation_complete",
                        "message_id": str(message.id),
                        "attachment_url": "",
                        "status": "failed",
                        "is_dummy": "static/" in attachment.file.name,
                        "human_message": None,
                        "human_message_timestamp": message.human_message_timestamp.isoformat(),
                        "avatar_message_timestamp": message.avatar_message_timestamp.isoformat(),
                        "attachment_id": str(attachment.id),
                    }
                )
                activity_logger.info("Chat image failed for message=%s", message.id)
        except Exception as e:
            activity_logger.exception("Error in _handle_chat_image_failure: %s", e)
        

def to_iso_utc(dt):
    if not dt:
        return None
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class TraitGroupListView(View):
    def get(self, request, *args, **kwargs):
        activity_logger.info("Fetching TraitGroups for persona_type")
        persona_type_id = request.GET.get("persona_type")

        if not persona_type_id:
            return JsonResponse({"error": "persona_type parameter is required"}, status=400)

        queryset = TraitGroup.objects.filter(persona_type_id=persona_type_id)

        data = [
            {
                "model": "personas.traitgroup",
                "pk": obj.pk,
                "fields": {
                    "persona_type": obj.persona_type_id,
                    "key": obj.key,
                    "label": obj.label,
                    "description": obj.description,
                    "sort_order": obj.sort_order,
                    "input_type": obj.input_type,
                    "is_required": obj.is_required,
                    "min_select": obj.min_select,
                    "max_select": obj.max_select,
                    "min_value": obj.min_value,
                    "max_value": obj.max_value,
                    "step": obj.step,
                    "active": obj.active,
                    "image": obj.image.url if obj.image else None,
                    "created_at": to_iso_utc(obj.created_at),
                    "updated_at": to_iso_utc(obj.updated_at),
                },
            }
            for obj in queryset
        ]
        activity_logger.info("TraitGroups fetched successfully for persona_type %s", persona_type_id)
        return JsonResponse(data, safe=False)


class TraitOptionListView(View):
    def get(self, request, *args, **kwargs):
        activity_logger.info("Fetching TraitOptions for trait_group")
        trait_group_id = request.GET.get("trait_group")

        if not trait_group_id:
            return JsonResponse({"error": "trait_group parameter is required"}, status=400)

        options = TraitOption.objects.filter(trait_group_id=trait_group_id, active=True)

        data = [
            {
                "model": "personas.traitoption",
                "pk": obj.pk,
                "fields": {
                    "trait_group": obj.trait_group_id,
                    "key": obj.key,
                    "label": obj.label,
                    "image": obj.image.url if obj.image else None,
                    "audio": obj.audio.url if obj.audio else None,
                    "active": obj.active,
                    "created_at": to_iso_utc(obj.created_at),
                    "updated_at": to_iso_utc(obj.updated_at),
                },
            }
            for obj in options
        ]
        activity_logger.info("TraitOptions fetched successfully for trait_group %s", trait_group_id)
        return JsonResponse(data, safe=False)


class PendingImageJobStatusAPIView(APIView):
    def get(self, request, avatar_id, avatar_photo_id):
        activity_logger.info("Fetching pending image job status for avatar ID: %s, photo ID: %s", avatar_id, avatar_photo_id)
        job = get_object_or_404(
            PendingImageJob,
            avatar_id=avatar_id,
            avatar_photo_id=avatar_photo_id,
        )
        serializer = PendingImageJobStatusSerializer(job)
        activity_logger.info("Pending image job status retrieved for avatar ID: %s, photo ID: %s", avatar_id, avatar_photo_id)
        return Response({"message": messages.STATUS_RETRIEVED_SUCCESS, **serializer.data}, status=status.HTTP_200_OK)


class AvatarLikeView(APIView):
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def post(self, request, avatar_id):
        activity_logger.info("Liking avatar ID: %s by user: %s", avatar_id, request.user)
        avatar = get_object_or_404(Avatar, pk=avatar_id)
        user = request.user

        if isinstance(user, GuestUser):
            activity_logger.warning("Guest user attempted to like avatar ID: %s", avatar_id)
            return Response({"message": messages.GUEST_CANNOT_LIKE}, status=status.HTTP_403_FORBIDDEN)

        try:
            like = AvatarLike.objects.all_with_deleted().filter(user=user, avatar=avatar).first()

            if like:
                if like.deleted_at:
                    # 🔥 Restore soft-deleted like
                    like.deleted_at = None
                    like.deleted_by = None
                    like.is_active = True
                    like.save(update_fields=["deleted_at", "deleted_by", "is_active"])
                    activity_logger.info("Avatar ID: %s re-liked by user: %s", avatar_id, user)
                    return Response({"message": messages.AVATAR_LIKED_SUCCESS, "liked": True}, status=status.HTTP_200_OK)
                else:
                    # Already liked — do nothing
                    activity_logger.info("Avatar ID: %s already liked by user: %s", avatar_id, user)
                    return Response({"message": messages.AVATAR_ALREADY_LIKED, "liked": True}, status=status.HTTP_200_OK)
            else:
                # Create new like
                AvatarLike.objects.create(user=user, avatar=avatar)
                activity_logger.info("Avatar ID: %s liked by user: %s", avatar_id, user)
                return Response({"message": messages.AVATAR_LIKED_SUCCESS, "liked": True}, status=status.HTTP_201_CREATED)

        except Exception as e:
            activity_logger.error("Error while liking avatar: %s", str(e))
            return Response({"message": "Something went wrong."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class TrendingAvatarsView(APIView):
    authentication_classes = [GuestAndUserJWTAuthentication]
    permission_classes = [IsAuthenticatedUserOrGuest]

    def get(self, request):
        activity_logger.info("Fetching trending avatars")
        # Get avatars ordered by likes count descending
        avatars = Avatar.objects.filter(visibility=Visibility.PUBLIC).annotate(
            likes_count=Count('liked_by_users')
        ).order_by('-likes_count', '-created_at')

        paginator = CustomPagination()
        paginated_qs = paginator.paginate_queryset(avatars, request)
        serializer = AvatarListSerializer(paginated_qs, many=True, context={"request": request})
        response = paginator.get_paginated_response(serializer.data)
        response.data["message"] = messages.AVATAR_TRENDING_SUCCESS
        activity_logger.info("Trending avatars fetched successfully")
        return response