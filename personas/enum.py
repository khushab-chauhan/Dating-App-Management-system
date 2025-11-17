from django.db import models
from django.utils.translation import gettext_lazy as _


class InputType(models.TextChoices):
    """
    Choice single: Age, Body Type…

    Choice multi: Clothes (tags)

    Slider/scale: Sexual Desire, Attitude (confirm identity modal)

    Text: “Girl Friend’s Name”

    Audio choice: Voice (needs audio preview)
    """
    SINGLE = "single", _("Single Choice")
    MULTI = "multi", _("Multi Choice")
    SCALE = "scale", _("Slider / Scale")
    TEXT = "text", _("Free Text")
    AUDIO = "audio", _("Audio Choice")


class Status(models.TextChoices):
    ACTIVE = "active", _("Active")
    ARCHIVED = "archived", _("Archived")
    DELETED = "deleted", _("Deleted")


class Character(models.TextChoices):
    CASUAL = "casual", _("Casual")
    NYMPHO = "nympho", _("Nympho")
    GIRLFRIEND = "girlfriend", _("Girlfriend")
    STEPMOM = "step_mom", _("Step Mom")
    SUBMISSIVE = "submissive", _("Submissive")
    LEWD = "lewd", _("Lewd")
    DOMINATRIX = "dominatrix", _("Dominatrix")
    INNOCENT = "innocent", _("Innocent")
    COUGAR = "cougar", _("Cougar")
    GAMER = "gamer", _("Gamer")
    MEAN = "mean", _("Mean")
    CRAZY = "crazy", _("Crazy")
    CHILDHOOD_FRIEND = "childhood_friend", _("Childhood Friend")
    TRANS = "trans", _("Trans")
    NURSE = "nurse", _("Nurse")
    LESBIAN = "lesbian", _("Lesbian")


class ImageGenerator(models.TextChoices):
    DEFAULT = "default", _("Default")
    REALISTIC = "realistic", _("Realistic")
    AMATEUR = "amateur", _("Amateur")
    FANTASY = "fantasy", _("Fantasy")


class Visibility(models.TextChoices):
    PUBLIC = "public", _("Public")
    PRIVATE = "private", _("Private")

class ImageGenerationStatus(models.TextChoices):
    PENDING = "pending", _("Pending")
    COMPLETED = "completed", _("Completed")
    FAILED = "failed", _("Failed")
    SUPERSEDED = "superseded", _("Superseded")
