"""Lightweight health probe for orchestrators (plain text, no auth)."""
from django.http import HttpResponse
from django.views import View


class HealthView(View):
    """GET ``/health`` → ``ok`` (200). Used by Docker healthchecks."""

    def get(self, request, *args, **kwargs):
        return HttpResponse("ok", content_type="text/plain", status=200)
