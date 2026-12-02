from rest_framework import serializers
from core.models import ERPRole, ERPRoleAssignment, ERPSettings, LiveMetalRate


class ERPRoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = ERPRole
        fields = ["id", "key", "name", "rank", "permissions"]


class ERPRoleAssignmentSerializer(serializers.ModelSerializer):
    role_key = serializers.CharField(source="role.key", read_only=True)

    class Meta:
        model = ERPRoleAssignment
        fields = ["id", "email", "role", "role_key"]


class ERPSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = ERPSettings
        fields = ["id", "key", "gst_rate", "data", "updated_at"]


class LiveMetalRateSerializer(serializers.ModelSerializer):
    class Meta:
        model = LiveMetalRate
        fields = [
            "gold_24k", "gold_22k", "gold_18k", "gold_14k", "gold_10k",
            "silver", "moissanite_per_carat", "lab_grown_per_carat", "natural_diamond_per_carat",
            "source", "source_row", "provider_rates", "last_updated",
        ]
