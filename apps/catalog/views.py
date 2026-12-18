from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.core.http import api_error, json_payload

from .services import calculate_pricing, catalog_payload


@require_GET
def catalog(request):
    return JsonResponse(catalog_payload())


@csrf_exempt
@require_POST
def quote(request):
    payload = json_payload(request)
    if payload is None:
        return api_error("El cuerpo JSON no es válido.", 400)
    try:
        return JsonResponse(calculate_pricing(payload))
    except (ValueError, TypeError) as error:
        return api_error(str(error), 400)