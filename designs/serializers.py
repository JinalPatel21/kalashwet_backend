import json
from pathlib import Path
from uuid import uuid4

from rest_framework import serializers

from designs.models import CustomDesignRequest, Design
from core.uploads import CAD, IMAGE, VIDEO, detect_extension, save_upload


class DesignSerializer(serializers.ModelSerializer):
    UPLOAD_FIELDS = ("images", "cadRhino", "cadStl", "video")
    UPLOAD_KINDS = {"images": {IMAGE}, "cadRhino": {CAD}, "cadStl": {CAD}, "video": {VIDEO}}

    designNumber = serializers.CharField(source="design_number", required=False)
    imageUrl = serializers.CharField(source="image_url", required=False, allow_blank=True)
    metalVariants = serializers.JSONField(source="metal_variants", required=False)
    cadRhinoFile = serializers.JSONField(source="cad_rhino_file", read_only=True)
    cadStlFile = serializers.JSONField(source="cad_stl_file", read_only=True)
    videoFile = serializers.JSONField(source="video_file", read_only=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)

    class Meta:
        model = Design
        fields = [
            "id", "designNumber", "title", "category", "description", "imageUrl",
            "files", "cadRhinoFile", "cadStlFile", "videoFile",
            "metalVariants", "diamonds", "createdAt", "updatedAt",
        ]

    def to_internal_value(self, data):
        raw = {k: v[-1] if isinstance(v, list) and len(v) == 1 else v for k, v in (data.lists() if hasattr(data, "lists") else data.items())}
        for key in ("metalVariants", "diamonds"):
            if isinstance(raw.get(key), str):
                try:
                    raw[key] = json.loads(raw[key]) if raw[key] else []
                except (TypeError, ValueError):
                    raise serializers.ValidationError({key: "Enter valid JSON data."})
        for key in self.UPLOAD_FIELDS:
            raw.pop(key, None)
        known = {"designNumber", "title", "category", "description", "imageUrl", "files", "metalVariants", "diamonds"}
        extra = {k: v for k, v in raw.items() if k not in known and k != "id"}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        if extra:
            validated["extra"] = extra
        return validated

    def validate(self, attrs):
        request = self.context.get("request")
        uploads = request.FILES if request else {}
        for key in self.UPLOAD_FIELDS:
            values = uploads.getlist(key) if key == "images" else ([uploads[key]] if key in uploads else [])
            max_bytes = 32 * 1024 * 1024 if key in {"cadRhino", "cadStl", "video"} else 8 * 1024 * 1024
            if any(item.size > max_bytes for item in values):
                raise serializers.ValidationError({key: f"Each uploaded file must be {max_bytes // (1024 * 1024)} MB or smaller."})
            kinds = self.UPLOAD_KINDS[key]
            if any(detect_extension(item, kinds) is None for item in values):
                raise serializers.ValidationError({key: f"Unsupported file type. Allowed: {', '.join(sorted(kinds))}."})
        return attrs

    @staticmethod
    def _save_file(upload, folder, kinds):
        return save_upload(upload, folder, kinds)

    def _apply_uploads(self, validated_data, instance=None):
        request = self.context.get("request")
        uploads = request.FILES if request else {}
        files = dict(instance.files or {}) if instance else {}
        images = uploads.getlist("images") if uploads else []
        if images:
            files["images"] = [self._save_file(item, "erp/designs/images", {IMAGE}) for item in images]
        elif validated_data.get("image_url") and not files.get("images"):
            files["images"] = [validated_data["image_url"]]
        validated_data["files"] = files

        field_map = {"cadRhino": "cad_rhino_file", "cadStl": "cad_stl_file", "video": "video_file"}
        for field, target in field_map.items():
            upload = uploads.get(field) if uploads else None
            if upload:
                folder = "erp/designs/videos" if field == "video" else "erp/designs/cad"
                validated_data[target] = {
                    "name": upload.name,
                    "contentType": upload.content_type,
                    "data": self._save_file(upload, folder, self.UPLOAD_KINDS[field]),
                }

    def create(self, validated_data):
        from core.base import make_code
        if not str(validated_data.get("design_number") or "").strip():
            validated_data["design_number"] = make_code("DES")
        self._apply_uploads(validated_data)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        extra = {**(instance.extra or {}), **(validated_data.pop("extra", {}) or {})}
        validated_data["extra"] = extra
        self._apply_uploads(validated_data, instance=instance)
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["id"] = str(data["id"])
        files = dict(data.get("files") or {})
        img_url = data.get("imageUrl") or ""
        images = list(files.get("images") or [])
        if not images and img_url:
            images = [img_url]
            files["images"] = images
        if not img_url and images:
            data["imageUrl"] = images[0]
        data["files"] = files
        return {**(instance.extra or {}), **data}


class CustomDesignRequestSerializer(serializers.ModelSerializer):
    customerName = serializers.CharField(source="customer_name", required=False, allow_blank=True)
    customerPhone = serializers.CharField(source="customer_phone", required=False, allow_blank=True)
    customerEmail = serializers.EmailField(source="customer_email", required=False, allow_blank=True)
    metalPurity = serializers.CharField(source="metal_purity", required=False, allow_blank=True)
    referenceFiles = serializers.JSONField(source="reference_files", read_only=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = CustomDesignRequest
        fields = [
            "id", "customerName", "customerPhone", "customerEmail",
            "category", "metalPurity", "budget", "notes", "status", "referenceFiles", "createdAt",
        ]

    def to_internal_value(self, data):
        raw = {k: v[-1] if isinstance(v, list) and len(v) == 1 else v for k, v in (data.lists() if hasattr(data, "lists") else data.items())}
        raw.pop("referenceFiles", None)
        known = {"customerName", "customerPhone", "customerEmail", "category", "metalPurity", "budget", "notes", "status"}
        extra = {k: v for k, v in raw.items() if k not in known and k != "id"}
        validated = super().to_internal_value({k: v for k, v in raw.items() if k in known})
        if extra:
            validated["extra"] = extra
        return validated

    def validate(self, attrs):
        request = self.context.get("request")
        files = request.FILES.getlist("referenceFiles") if request else []
        if len(files) > 4:
            raise serializers.ValidationError({"referenceFiles": "Upload up to four reference images."})
        if any(file.size > 8 * 1024 * 1024 for file in files):
            raise serializers.ValidationError({"referenceFiles": "Each reference image must be 8 MB or smaller."})
        if any(detect_extension(file, {IMAGE}) is None for file in files):
            raise serializers.ValidationError({"referenceFiles": "Reference files must be JPEG, PNG, WebP or GIF images."})
        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        files = request.FILES.getlist("referenceFiles") if request else []
        if files:
            references = []
            for upload in files:
                url = save_upload(upload, "erp/custom-requests", {IMAGE}, field="referenceFiles")
                references.append({"name": Path(upload.name).name, "contentType": upload.content_type, "url": url})
            validated_data["reference_files"] = references
        return super().create(validated_data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["id"] = str(data["id"])
        data["budget"] = float(instance.budget)
        return {**(instance.extra or {}), **data}
