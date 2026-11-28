from rest_framework_simplejwt.serializers import TokenObtainPairSerializer


class TokenObservatorioSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["is_staff"] = user.is_staff
        token["username"] = user.get_username()
        return token
