from .services import metal_rate_memo


class MetalRateMemoMiddleware:
    """Memoise metal-rate lookups for the duration of one request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with metal_rate_memo():
            return self.get_response(request)
