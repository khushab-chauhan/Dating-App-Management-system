# permissions.py

from django.contrib.auth import get_user_model
from rest_framework.permissions import BasePermission

from account.models import GuestUser

User = get_user_model()

class IsAuthenticatedUserOrGuest(BasePermission):
    """
    Allows access to authenticated users (normal or guest).
    """

    def has_permission(self, request, view):
        user = request.user
        return user and (isinstance(user, User) or isinstance(user, GuestUser))
