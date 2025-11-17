from rest_framework_simplejwt.tokens import RefreshToken


class CustomRefreshToken(RefreshToken):
    """Custom refresh token that can handle both regular and guest users"""
    
    @classmethod
    def for_user(cls, user):
        """Create a refresh token for any user type"""
        token = cls()
        
        # Check if it's a guest user
        if hasattr(user, 'device_id'):  # GuestUser has device_id
            token['user_id'] = str(user.id)
            token['user_type'] = 'guest'
            token['device_id'] = user.device_id
            token['device_type'] = user.device_type
        
        return token 