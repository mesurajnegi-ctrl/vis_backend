"""Admin-only access to immutable administrative action history."""

from django.core.paginator import Paginator
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import IsApplicationAdmin
from apps.users.models import AdminAuditLog


class AdminAuditLogAPIView(APIView):
    """Search a bounded page of administrative mutation events."""

    permission_classes = [IsAuthenticated, IsApplicationAdmin]

    def get(self, request):
        events = AdminAuditLog.objects.select_related("actor")
        for query_param, field in (
            ("action", "action"),
            ("target_type", "target_type"),
        ):
            value = str(request.query_params.get(query_param, "")).strip()
            if value:
                events = events.filter(**{field: value[:80]})
        for query_param, field in (
            ("target_id", "target_id"),
            ("actor_id", "actor_id"),
        ):
            value = request.query_params.get(query_param)
            if value:
                try:
                    events = events.filter(**{field: int(value)})
                except (TypeError, ValueError):
                    return Response(
                        {"detail": f"{query_param} must be a valid integer."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        try:
            page_number = max(int(request.query_params.get("page", 1)), 1)
            page_size = min(
                max(int(request.query_params.get("page_size", 20)), 1),
                100,
            )
        except (TypeError, ValueError):
            return Response(
                {"detail": "page and page_size must be valid integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        page = Paginator(events, page_size).get_page(page_number)
        return Response(
            {
                "results": [
                    {
                        "id": event.id,
                        "actor": {
                            "id": event.actor_id,
                            "name": event.actor.name or event.actor.email,
                        },
                        "action": event.action,
                        "target_type": event.target_type,
                        "target_id": event.target_id,
                        "changes": event.changes,
                        "created_at": event.created_at,
                    }
                    for event in page.object_list
                ],
                "pagination": {
                    "page": page.number,
                    "pages": page.paginator.num_pages,
                    "total": page.paginator.count,
                    "page_size": page_size,
                },
            }
        )
