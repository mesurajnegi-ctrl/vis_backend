from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.api_cache import get_api_cache_revision


class DashboardCacheRevisionAPIView(APIView):
    """Return a role-scoped revision for persistent dashboard cache entries."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        role_to_endpoint = {
            "user": "user-dashboard",
            "owner": "owner-dashboard",
            "admin": "admin-dashboard",
        }
        endpoint = role_to_endpoint.get(request.user.role)
        if endpoint is None or (
            request.user.role == "admin" and not request.user.is_staff
        ):
            response = Response({"detail": "Dashboard access required."}, status=403)
            response["Cache-Control"] = "private, no-store"
            return response

        revision = get_api_cache_revision(endpoint, request.user.pk)
        if revision is None:
            response = Response(
                {"detail": "Dashboard cache revisions are temporarily unavailable."},
                status=503,
            )
            response["Cache-Control"] = "private, no-store"
            return response

        response = Response({"revision": revision})
        response["Cache-Control"] = "private, no-store"
        return response
