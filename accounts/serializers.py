from decimal import Decimal

from django.contrib.auth import password_validation
from django.contrib.auth.models import Group
from django.db import transaction
from rest_framework import serializers

from accounts import roles
from accounts.models import ProviderProfile, User
from wallet.models import Wallet


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(write_only=True)
    role = serializers.ChoiceField(choices=roles.ALL_ROLES)
    per_minute_rate = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
    )

    def validate_username(self, value):
        if User.objects.filter(username=value).exists():
            raise serializers.ValidationError("This username is taken.")
        return value

    def validate_password(self, value):
        password_validation.validate_password(value)
        return value

    def validate(self, attrs):
        if attrs["role"] == roles.PROVIDER and "per_minute_rate" not in attrs:
            raise serializers.ValidationError(
                {"per_minute_rate": "Required for PROVIDER accounts."}
            )
        if attrs["role"] == roles.CONSUMER and "per_minute_rate" in attrs:
            raise serializers.ValidationError(
                {"per_minute_rate": "Only PROVIDER accounts have a rate."}
            )
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        user = User.objects.create_user(
            username=validated_data["username"],
            password=validated_data["password"],
        )
        role = validated_data["role"]
        user.groups.add(Group.objects.get(name=role))
        if role == roles.CONSUMER:
            Wallet.objects.create(user=user)
        else:
            ProviderProfile.objects.create(
                user=user, per_minute_rate=validated_data["per_minute_rate"]
            )
        return user


class MeSerializer(serializers.ModelSerializer):
    role = serializers.CharField(read_only=True)
    per_minute_rate = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "role", "per_minute_rate"]

    def get_per_minute_rate(self, user):
        profile = getattr(user, "provider_profile", None)
        return str(profile.per_minute_rate) if profile else None
