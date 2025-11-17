# personas/urls.py
from django.conf import settings
from django.conf.urls.static import static
from django.urls import path

from .views import AvatarCreateView, AvatarPreviewStatusView
from .views import PartialAvatarCreateView
from .views import AvatarDetailView
from .views import AvatarLikeView
from .views import AvatarListView
from .views import CharacterListView
from .views import GenerateSingleAvatarImageFreeView
from .views import GenerateSingleAvatarImageView
from .views import GlobalAvatarListView
from .views import ImageCallbackAPIView
from .views import ImageGenerationBackGroundPropmtListAPI
from .views import ImageGeneratorListView
from .views import PendingImageJobStatusAPIView
from .views import PersonaConfigView
from .views import TraitGroupListView
from .views import TraitOptionListView
from .views import TrendingAvatarsView
from .views import UserLikedAvatarListView

urlpatterns = [
    path("categories/", PersonaConfigView.as_view(), name="persona-config"),
    path("avatar-create/", AvatarCreateView.as_view(), name="create-avatar"),
    path("avatar-list/", AvatarListView.as_view(), name="list-avatar"),
    path("avatar-partial-create/", PartialAvatarCreateView.as_view(), name="partial-create-avatar"),
    path("avatar-preview-status/<int:preview_avatar_id>/", AvatarPreviewStatusView.as_view(), name="avatar-preview-status"),
    path("avatar-list/global/", GlobalAvatarListView.as_view(), name="global-avatar-list"),
    path("avatar-list/favourite/", UserLikedAvatarListView.as_view(), name="favourite-avatar-list"),
    path("avatar-detail/<int:pk>/", AvatarDetailView.as_view(), name="avatar-detail"),
    path("characters/", CharacterListView.as_view(), name="character-list"),
    path("image-generator/", ImageGeneratorListView.as_view(), name="image-generator"),
    path("image-generator-bg-prompt/", ImageGenerationBackGroundPropmtListAPI.as_view(), name="image-generator-bg-promot"),
    path("<int:avatar_id>/generate-photo/<int:photo_id>", GenerateSingleAvatarImageView.as_view(), name="generate_single_avatar_photo"),
    path("<int:avatar_id>/generate-photo-free/<int:photo_id>", GenerateSingleAvatarImageFreeView.as_view(), name="generate_single_avatar_photo_free"),
    path("text-to-image/webhook/image-callback/", ImageCallbackAPIView.as_view(), name="image-callback"),
    path("trait-groups/", TraitGroupListView.as_view(), name="trait-group-list"),
    path("trait-options/", TraitOptionListView.as_view(), name="trait-options-list"),
    path(
        "<int:avatar_id>/photos/<int:avatar_photo_id>/job-status/",
        PendingImageJobStatusAPIView.as_view(),
        name="pending-image-job-status",
    ),
    path("avatar-like/toggle/<int:avatar_id>/", AvatarLikeView.as_view(), name="toggle-avatar-like"),
    path("avatar-list/trending/", TrendingAvatarsView.as_view(), name="trending-avatars"),
] + static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
