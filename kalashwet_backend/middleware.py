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
