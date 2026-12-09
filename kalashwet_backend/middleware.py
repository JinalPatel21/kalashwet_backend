from django.conf import settings
from django.http import HttpResponse, HttpResponseNotFound
from django.utils.deprecation import MiddlewareMixin


class HealthCheckMiddleware(MiddlewareMixin):
    """Answers /ping/ with a plain 200 before Django's URL resolver runs."""

    def process_request(self, request):
        if getattr(request, 'path_info', request.META.get('PATH_INFO', '')) == '/ping/':
            return HttpResponse('pong!')


class AdminGateMiddleware(MiddlewareMixin):
    """Hide Django's built-in /admin/ site unless ADMIN_ENABLED is enabled."""

    def process_request(self, request):
        admin_prefix = '/' + getattr(settings, 'ADMIN_URL', 'admin/').lstrip('/')
        if not getattr(settings, 'ADMIN_ENABLED', settings.DEBUG) and request.path.startswith(admin_prefix):
            return HttpResponseNotFound()


class ActivityLogMiddleware(MiddlewareMixin):
    """Record every change made through the ERP API (POST / PUT / PATCH / DELETE on /v1/).

    The user is read after the view ran (DRF puts the signed-in user on the
    request then). Secrets are blanked; large bodies are cut short.
    """

    SECRET_WORDS = ("password", "pin", "token", "secret", "otp", "apikey", "api_key")
    SKIP_PATHS = ("/v1/auth/", "/v1/rates/live")

    def process_request(self, request):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if "multipart" in (request.META.get("CONTENT_TYPE") or "").lower():
                request._activity_body = b'{"note": "file upload"}'  # never read uploads into memory here
                return
            try:
                request._activity_body = request.body[:20000]
            except Exception:  # noqa: BLE001 - streamed / already read bodies are skipped
                request._activity_body = b""

    def _clean(self, value, depth=0):
        if depth > 4:
            return "..."
        if isinstance(value, dict):
            return {k: ("***" if any(w in str(k).lower() for w in self.SECRET_WORDS) else self._clean(v, depth + 1))
                    for k, v in list(value.items())[:60]}
        if isinstance(value, list):
            return [self._clean(v, depth + 1) for v in value[:30]]
        if isinstance(value, str) and len(value) > 300:
            return value[:300] + "..."
        return value

    def process_response(self, request, response):
        try:
            path = request.path
            if (request.method not in ("POST", "PUT", "PATCH", "DELETE") or not path.startswith("/v1/")
                    or path.startswith(self.SKIP_PATHS)):
                return response
            import json

            from core.models import ActivityLog

            raw = getattr(request, "_activity_body", b"") or b""
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                body = {"note": "non-JSON body"}
            user = getattr(request, "user", None)
            name = ""
            if user is not None and getattr(user, "is_authenticated", False):
                full = getattr(user, "get_full_name", None)
                name = (full() if callable(full) else "") or str(getattr(user, "name", "") or "") or (
                    user.get_username() if hasattr(user, "get_username") else str(user))
            ActivityLog.objects.create(
                user_name=name[:150], method=request.method, path=path[:300],
                status_code=getattr(response, "status_code", 0) or 0,
                body=self._clean(body if isinstance(body, (dict, list)) else {"value": body}),
                ip=(request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or "")[:64],
            )
        except Exception as exc:  # noqa: BLE001 - logging must never break the request
            import logging
            logging.getLogger(__name__).warning("Activity log not saved: %s", exc)
        return response
