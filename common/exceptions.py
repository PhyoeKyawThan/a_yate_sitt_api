from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from common.idempotency import DomainError


def api_exception_handler(exc, context):
    if isinstance(exc, DomainError):
        return Response({"code": exc.code, "message": exc.message, "details": exc.details}, status=exc.status_code)
    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, APIException):
        code = getattr(exc, "default_code", "API_ERROR")
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            return response
        message = "Request rejected."
        details = exc.detail
        if isinstance(exc.detail, str):
            message = exc.detail
            details = {}
        elif isinstance(exc.detail, list):
            details = {"errors": exc.detail}
        return Response({"code": code, "message": message, "details": details}, status=response.status_code)
    return response
