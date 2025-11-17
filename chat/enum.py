from django.db.models import TextChoices
from django.utils.translation import gettext_lazy as _

class MessageType(TextChoices):
    TEXT = 'text', _('Text')
    MEDIA = 'media', _('Media')
    
class AttachmentType(TextChoices):
    IMAGE = 'image', _('Image')
    VIDEO = 'video', _('Video')
    AUDIO = 'audio', _('Audio')
    FILE = 'file', _('File')