# personas/serializers.py

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.db import transaction
from django.templatetags.static import static
# avatars/serializers.py
from rest_framework import serializers

from account.models import GuestUser
from chat.models import Chat
from chat.serializers import ChatSerializer

from .enum import InputType
from .enum import Visibility
from .models import Avatar, PublicAvatarPhotoGeneration
from .models import AvatarLike
from .models import AvatarPhoto
from .models import AvatarTraitOption
from .models import GuestAvatarMapping
from .models import PendingImageJob
from .models import PersonaType
from .models import TraitGroup
from .models import TraitOption


class TraitOptionSerializer(serializers.ModelSerializer):

    class Meta:
        model = TraitOption
        fields = ["id", "label", "image", "audio"]


class TraitGroupSerializer(serializers.ModelSerializer):
    sub_categories = TraitOptionSerializer(source="options", many=True, read_only=True)

    class Meta:
        model = TraitGroup
        fields = [
            "id",
            "label",
            "sort_order",
            "input_type",
            "is_required",
            "image",
            "sub_categories",
        ]


class PersonaTypeSerializer(serializers.ModelSerializer):
    categories = TraitGroupSerializer(source="trait_groups", many=True, read_only=True)

    class Meta:
        model = PersonaType
        fields = ["id", "code", "label", "categories"]


class OptionInputSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    label = serializers.CharField(read_only=True)
    image = serializers.URLField(allow_null=True, required=False)
    audio = serializers.URLField(allow_null=True, required=False)


class CategoryInputSerializer(serializers.Serializer):
    id = serializers.PrimaryKeyRelatedField(
        queryset=TraitGroup.objects.all(), source="trait_group"
    )
    value_number = serializers.FloatField(required=False)
    value_text = serializers.CharField(required=False)

    def validate(self, data):
        itype = data["trait_group"].input_type
        if itype == InputType.SCALE and "value_number" not in data:
            raise serializers.ValidationError(
                "`value_number` is required for scale inputs."
            )
        if itype == InputType.TEXT and "value_text" not in data:
            raise serializers.ValidationError(
                "`value_text` is required for text inputs."
            )
        return data


class AvatarCreateSerializer(serializers.ModelSerializer):
    persona_type_id = serializers.PrimaryKeyRelatedField(
        source="persona_type", queryset=PersonaType.objects.all(), write_only=True
    )
    # voice_option_id = serializers.PrimaryKeyRelatedField(
    #     source="voice_option",
    #     queryset=TraitOption.objects.filter(trait_group__key="voice"),
    #     required=False,
    #     allow_null=True,
    #     write_only=True,
    # )
    sub_categories = OptionInputSerializer(
        many=True, write_only=True, help_text="List of selected TraitOption objects"
    )
    # categories = CategoryInputSerializer(many=True, write_only=True)

    class Meta:
        model = Avatar
        fields = [
            "id",
            "persona_type_id",
            "name",
            # "voice_option_id",
            # "character",
            # "image_generator",
            "visibility",
            "sub_categories",
            # "categories",
        ]
        read_only_fields = ["id"]

    @transaction.atomic
    def create(self, validated_data):
        option_payloads = validated_data.pop("sub_categories", [])
        # cat_payloads = validated_data.pop("categories", [])

        # grab request & user once
        request = self.context["request"]
        request_user = request.user
        
        is_guest = isinstance(request_user, GuestUser)

        # build kwargs for Avatar.create()
        avatar_kwargs = {
            "persona_type": validated_data["persona_type"],
            "name": validated_data["name"],
            # "voice_option": validated_data.get("voice_option"),
            # "character": validated_data["character"],
            # "image_generator": validated_data["image_generator"],
            "visibility": Visibility.PRIVATE
        }
        if not is_guest:
            avatar_kwargs["user"] = request_user

        # create the Avatar
        avatar = Avatar.objects.create(**avatar_kwargs)

        # Guest user mapping
        if is_guest:
            GuestAvatarMapping.objects.create(
                avatar=avatar,
                user=request_user
            )

        selections = []
        # 1) handle categories (scale/text)
        # for payload in cat_payloads:
        #     tg = payload["trait_group"]
        #     vnum = payload.get("value_number")
        #     vtext = payload.get("value_text")

        #     selections.append(
        #         AvatarTraitOption(
        #             avatar=avatar,
        #             trait_group=tg,
        #             trait_option=None,
        #             value_number=vnum,
        #             value_text=vtext,
        #         )
        #     )

        for payload in option_payloads:
            opt_id = payload.get("id")
            try:
                trait_option = TraitOption.objects.select_related("trait_group").get(
                    id=opt_id
                )
            except TraitOption.DoesNotExist:
                raise serializers.ValidationError(
                    {"sub_categories": f"TraitOption with ID {opt_id} does not exist."}
                )
            selections.append(
                AvatarTraitOption(
                    avatar=avatar,
                    trait_group=trait_option.trait_group,
                    trait_option=trait_option,
                )
            )

        AvatarTraitOption.objects.bulk_create(selections)
        return avatar


class PersonaTypeMiniSerializer(serializers.ModelSerializer):
    class Meta:
        model = PersonaType
        fields = ["id", "code", "label"]


class VoiceOptionMiniSerializer(TraitOptionSerializer):
    class Meta(TraitOptionSerializer.Meta):
        fields = ["id", "key", "label", "image", "audio"]


class AvatarImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = AvatarPhoto
        fields = ["id", "image"]


# avatar/serializers.py

class AvatarListSerializer(serializers.ModelSerializer):
    chat = serializers.SerializerMethodField()
    categories = serializers.SerializerMethodField()
    persona_type = serializers.SerializerMethodField()
    is_liked = serializers.SerializerMethodField()
    likes_count = serializers.SerializerMethodField()
    age = serializers.SerializerMethodField()
    
    class Meta:
        model = Avatar
        fields = [
            "id",
            "name",
            "status",
            "visibility",
            "categories",
            "created_at",
            "cover_image",
            "chat",
            "persona_type",
            "is_liked",
            "likes_count",
            "age",
        ]

    def get_chat(self, avatar):
        request = self.context.get("request")
        user = request.user if request else None
        
        if isinstance(user, AnonymousUser):
            return None 
        elif isinstance(user, GuestUser):
            chat = Chat.objects.filter(avatar=avatar).first()
        else:
            chat = Chat.objects.filter(avatar=avatar, user=user).first()

        if chat:
            data = ChatSerializer(chat, context=self.context).data
            data.pop("avatar", None)  # 🧹 Remove the 'avatar' key if present
            return data
        return None

    def get_age(self, avatar):
        """Return the age label (e.g., '23-27') for this avatar, if set."""
        trait = (
            AvatarTraitOption.objects
            .filter(avatar=avatar, trait_group__key="age")
            .select_related("trait_option")
            .first()
        )
        if not trait:
            return None

        # Prefer trait_option.label if available
        if trait.trait_option:
            return trait.trait_option.label

        # Fallback to free text or number
        return trait.value_text or (str(trait.value_number) if trait.value_number is not None else None)
    
    def get_persona_type(self, avatar):
        return avatar.persona_type.code

    def get_is_liked(self, avatar):
        request = self.context.get("request")
        user = getattr(request, "user", None)

        if isinstance(user, AnonymousUser):
            return False
        if isinstance(user, GuestUser):
            return False
        if hasattr(user, "is_authenticated") and user.is_authenticated:
            return avatar.liked_by_users.filter(user=user).exists()
        return False

    def get_likes_count(self, avatar):
        return avatar.liked_by_users.count()

    def get_categories(self, avatar):
        request = self.context.get("request")

        # Step 1: Fetch ALL trait groups
        trait_groups = TraitGroup.objects.filter(persona_type=avatar.persona_type)

        # Step 2: Fetch the avatar’s selections
        selections = AvatarTraitOption.objects.filter(avatar=avatar).select_related(
            "trait_group", "trait_option"
        )

        # Step 3: Build a lookup map of selected options by group
        grouped_selections = {}
        for sel in selections:
            group_id = sel.trait_group_id
            if group_id not in grouped_selections:
                grouped_selections[group_id] = []
            opt = sel.trait_option
            image_url = request.build_absolute_uri(opt.image.url) if opt and opt.image else None
            audio_url = request.build_absolute_uri(opt.audio.url) if opt and opt.audio else None

            option_data = {
                "id": opt.id if opt else None,
                "label": opt.label if opt else None,
                "image": image_url,
                "audio": audio_url,
            }

            if sel.trait_group.input_type == "scale":
                option_data["value_number"] = sel.value_number
            elif sel.trait_group.input_type == "text":
                option_data["value_text"] = sel.value_text

            grouped_selections[group_id].append(option_data)

        # Step 4: Return ALL groups, with options (possibly empty list)
        result = []
        for group in trait_groups:
            result.append({
                "category_id": group.id,
                "label": group.label,
                "input_type": group.input_type,
                "options": grouped_selections.get(group.id, []),
            })

        return result


class AvatarChatPromptSerializer(AvatarListSerializer):
    persona_type = PersonaTypeMiniSerializer(read_only=True)
    categories = serializers.SerializerMethodField() 

    class Meta(AvatarListSerializer.Meta):
        fields = [
            "id",
            "name",
            "status",
            "visibility",
            "categories",  
            "created_at",
            "persona_type",
            "updated_at",
            "description",
        ]

    def get_categories(self, avatar):
        request = self.context.get("request", None)

        selections = AvatarTraitOption.objects.filter(avatar=avatar).select_related(
            "trait_group", "trait_option"
        )

        grouped = {}
        for sel in selections:
            group = sel.trait_group
            opt = sel.trait_option

            audio_url = None
            if request and opt and opt.audio:
                audio_url = request.build_absolute_uri(opt.audio.url)

            if group.id not in grouped:
                grouped[group.id] = {
                    "category_id": group.id,
                    "label": group.label,
                    "input_type": group.input_type,
                    "options": [],
                }

            option_data = {
                "id": opt.id if opt else None,
                "label": opt.label if opt else None,
            }

            if audio_url:
                option_data["audio"] = audio_url

            if group.input_type == "scale":
                option_data["value_number"] = sel.value_number
            elif group.input_type == "text":
                option_data["value_text"] = sel.value_text

            grouped[group.id]["options"].append(option_data)

        return list(grouped.values())



class AvatarReadSerializer(AvatarListSerializer):
    persona_type = PersonaTypeMiniSerializer(read_only=True)
    photos = serializers.SerializerMethodField()

    class Meta(AvatarListSerializer.Meta):
        fields = AvatarListSerializer.Meta.fields + [
            "persona_type",
            "updated_at",
            "description",
            "photos",
        ]


    def get_photos(self, obj):
        request = self.context.get("request")
        user = getattr(request, "user", None)

        photos = []
        all_photos = list(obj.photos.all().order_by('id'))  # ✅ Added ordering for consistency

        is_authenticated_real_user = (
            user and 
            hasattr(user, 'is_authenticated') and 
            user.is_authenticated and 
            not isinstance(user, GuestUser)
        )
        is_guest_user = isinstance(user, GuestUser)

        # ✅ PUBLIC AVATAR: Apply 3/3 rule for authenticated users
        if obj.visibility == Visibility.PUBLIC and (is_authenticated_real_user or is_guest_user):
            # Get generated photo IDs for this user
            if is_guest_user:
                generated_photo_ids = set(
                    PublicAvatarPhotoGeneration.objects.filter(
                        avatar_photo__avatar=obj,
                        guest_user=user
                    ).values_list('avatar_photo_id', flat=True)
                )
            else:
                generated_photo_ids = set(
                    PublicAvatarPhotoGeneration.objects.filter(
                        avatar_photo__avatar=obj,
                        user=user
                    ).values_list('avatar_photo_id', flat=True)
                )

            real_count = 0

            for photo in all_photos:
                job = photo.image_jobs.first()
                status_val = job.status if job else None

                is_dummy = photo.is_dummy
                file_path = static(f"{photo.image}") if photo.is_dummy else (photo.image.url if photo.image else None)

                if file_path:
                    if not photo.is_dummy:
                        if photo.id in generated_photo_ids:
                            # User unlocked this photo
                            is_dummy = False
                        else:
                            # Apply 3/3 rule
                            if real_count < 3:
                                is_dummy = False
                                real_count += 1
                            else:
                                is_dummy = True

                    file_url = f"{settings.BE_DOMAIN}{file_path}"

                    photos.append({
                        "id": photo.id,
                        "image": file_url,
                        "is_dummy": is_dummy,
                        "status": status_val
                    })

        # ✅ NON-PUBLIC or UNAUTHENTICATED: Show all photos as-is
        else:
            for photo in all_photos:
                job = photo.image_jobs.first()
                status_val = job.status if job else None

                file_path = static(f"{photo.image}") if photo.is_dummy else (photo.image.url if photo.image else None)

                if file_path:
                    file_url = f"{settings.BE_DOMAIN}{file_path}"

                    photos.append({
                        "id": photo.id,
                        "image": file_url,
                        "is_dummy": photo.is_dummy,
                        "status": status_val
                    })

        return photos


class ChoiceSerializer(serializers.Serializer):
    value = serializers.CharField()
    label = serializers.CharField()


class PendingImageJobStatusSerializer(serializers.ModelSerializer):
    class Meta:
        model = PendingImageJob
        fields = ["job_id", "status", "error", "avatar", "avatar_photo", "user"]


