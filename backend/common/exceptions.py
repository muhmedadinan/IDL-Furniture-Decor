from math import ceil

from rest_framework.exceptions import Throttled
from rest_framework.views import exception_handler as drf_exception_handler


def api_exception_handler(exc, context):
    response = drf_exception_handler(exc, context)

    if response is not None and isinstance(exc, Throttled):
        wait = ceil(exc.wait) if exc.wait is not None else None
        response.data = {
            "success": False,
            "message": "Request was throttled. Please try again later.",
            "retry_after_seconds": wait,
        }

    return response
