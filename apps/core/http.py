import json

from django.http import JsonResponse


def json_payload(request):
    try:
        payload = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def api_error(message, status):
    return JsonResponse({"error": message}, status=status)