from django.conf import settings


def show_toolbar(request):
    if not settings.DEBUG:
        return False
    path = request.path or ""
    if path.startswith("/v1/") or path.startswith("/api/"):
        return False
    return True


DEBUG_TOOLBAR_CONFIG = {
    "INTERCEPT_REDIRECTS": False,
    "SHOW_TOOLBAR_CALLBACK": show_toolbar,
    "INSERT_BEFORE": "</head>",
    "RENDER_PANELS": True,
    "PRETTIFY_SQL": False,
    "IS_RUNNING_TESTS": False,
}

if settings.DEBUG:
    MIDDLEWARE = ["debug_toolbar.middleware.DebugToolbarMiddleware", ] + settings.MIDDLEWARE