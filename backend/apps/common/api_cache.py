"""Opt-in, account-scoped response caching for approved DRF GET views."""

import atexit
import hashlib
import json
import logging
import time
from collections.abc import Callable
from functools import wraps
from threading import Lock
from typing import Concatenate, ParamSpec, TypeVar
from uuid import uuid4

from django.conf import settings
from redis import Redis
from redis.exceptions import RedisError
from rest_framework.request import Request
from rest_framework.utils.encoders import JSONEncoder
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

P = ParamSpec("P")
ViewT = TypeVar("ViewT")

logger = logging.getLogger(__name__)
CACHE_KEY_VERSION = "v5"
CACHE_VALUE_VERSION = 2
CACHE_GENERATION_TTL_SECONDS = 120
CACHE_FILL_LOCK_TIMEOUT_SECONDS = 30
CACHE_FILL_WAIT_ATTEMPTS = 5
CACHE_FILL_WAIT_SECONDS = 0.05
MAX_CACHE_RESPONSE_BYTES = 256 * 1024
PERSISTENT_REVISION_ENDPOINTS = frozenset({
    "user-dashboard",
    "owner-dashboard",
    "admin-dashboard",
})
RESPONSE_HEADERS_TO_CACHE = ("Content-Type", "Content-Language")
SUPPORTED_VARY_HEADERS = frozenset({"accept", "accept-language"})
CACHE_OPERATION_ERRORS = (
    RedisError,
    TypeError,
    ValueError,
    UnicodeDecodeError,
    RecursionError,
)
CACHE_SERIALIZATION_ERRORS = (
    TypeError,
    ValueError,
    UnicodeDecodeError,
    RecursionError,
)
LOCK_RELEASE_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""
GENERATION_BUMP_SCRIPT = """
local value = redis.call("incr", KEYS[1])
redis.call("expire", KEYS[1], ARGV[1])
return value
"""
_client: Redis | None = None
_client_lock = Lock()


class RedisResponseCache:
    """Small direct-Redis adapter for versioned JSON response values."""

    def get(self, key: str) -> object | None:
        value = _get_redis_client().get(key)
        if value is None:
            return None
        try:
            if isinstance(value, bytes):
                value = value.decode("utf-8")
        except UnicodeDecodeError:
            _get_redis_client().delete(key)
            return None
        if not isinstance(value, str):
            _get_redis_client().delete(key)
            return None
        if len(value.encode("utf-8")) > MAX_CACHE_RESPONSE_BYTES:
            _get_redis_client().delete(key)
            return None
        try:
            return json.loads(value, parse_constant=_reject_json_constant)
        except (ValueError, UnicodeDecodeError):
            _get_redis_client().delete(key)
            return None

    def get_generations(self, keys: list[str]) -> list[int]:
        values = _get_redis_client().mget(keys)
        return [int(value or 0) for value in values]

    def get_revision_tokens(self, keys: list[str]) -> list[str]:
        client = _get_redis_client()
        epoch_key = f"{settings.REDIS_KEY_PREFIX}:api-response-revision-epoch"
        client.set(epoch_key, uuid4().hex, nx=True)
        epoch = client.get(epoch_key)
        values = client.mget(keys)
        return [
            str(epoch or ""),
            *(str(value or "0") for value in values),
        ]

    def bump_generation(self, key: str) -> None:
        _get_redis_client().eval(
            GENERATION_BUMP_SCRIPT,
            1,
            key,
            CACHE_GENERATION_TTL_SECONDS,
        )

    def bump_persistent_revision(self, key: str) -> None:
        _get_redis_client().incr(key)

    def set(self, key: str, value: object, *, timeout: int) -> None:
        serialized = json.dumps(
            value,
            cls=JSONEncoder,
            separators=(",", ":"),
            allow_nan=False,
        )
        _get_redis_client().set(key, serialized, ex=timeout)

    def add(self, key: str, value: str, *, timeout: int) -> bool:
        return bool(_get_redis_client().set(key, value, nx=True, ex=timeout))

    def delete(self, key: str) -> None:
        _get_redis_client().delete(key)

    def release_lock(self, key: str, token: str) -> None:
        _get_redis_client().eval(LOCK_RELEASE_SCRIPT, 1, key, token)


cache = RedisResponseCache()


def invalidate_api_cache(
    endpoint_prefixes: tuple[str, ...],
    *,
    user_ids: tuple[int, ...] | None = None,
) -> None:
    """Invalidate cached endpoints globally or for specific accounts."""
    client_prefix = settings.REDIS_KEY_PREFIX
    for endpoint in endpoint_prefixes:
        scopes = (
            ("global",)
            if user_ids is None
            else tuple(f"user:{user_id}" for user_id in set(user_ids))
        )
        for scope in scopes:
            if endpoint in PERSISTENT_REVISION_ENDPOINTS:
                revision_key = (
                    f"{client_prefix}:api-response-revision:{endpoint}:{scope}"
                )
                started_at = time.monotonic()
                try:
                    cache.bump_persistent_revision(revision_key)
                except CACHE_OPERATION_ERRORS as error:
                    _log_cache_failure(
                        endpoint,
                        "revision_invalidate",
                        error,
                        started_at,
                    )

            key = (
                f"{client_prefix}:api-response-generation:{endpoint}:"
                f"{scope}"
            )
            started_at = time.monotonic()
            try:
                cache.bump_generation(key)
            except CACHE_OPERATION_ERRORS as error:
                _log_cache_failure(
                    endpoint,
                    "invalidate",
                    error,
                    started_at,
                )


def get_api_cache_revision(key_prefix: str, user_id: object) -> str | None:
    """Return a durable revision token for persistent browser-side dashboard data."""
    client_prefix = settings.REDIS_KEY_PREFIX
    keys = (
        f"{client_prefix}:api-response-revision:{key_prefix}:global",
        f"{client_prefix}:api-response-revision:{key_prefix}:user:{user_id}",
    )
    started_at = time.monotonic()
    try:
        revisions = cache.get_revision_tokens(list(keys))
    except CACHE_OPERATION_ERRORS as error:
        _log_cache_failure(key_prefix, "revision_read", error, started_at)
        return None
    if len(revisions) != 3 or not revisions[0]:
        error = ValueError("Redis returned an invalid cache revision count.")
        _log_cache_failure(key_prefix, "revision_read", error, started_at)
        return None
    _log_cache_event(
        "revision_read",
        key_prefix,
        duration_ms=_elapsed_ms(started_at),
    )
    return ":".join(revisions)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Unsupported JSON constant: {value}")


def _get_redis_client() -> Redis:
    """Create one pooled client per process, only when a cache op is needed."""
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                redis_url = settings.REDIS_URL
                if not redis_url:
                    raise RedisError("REDIS_URL is not configured.")
                _client = Redis.from_url(
                    redis_url,
                    socket_connect_timeout=settings.REDIS_SOCKET_CONNECT_TIMEOUT,
                    socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
                    health_check_interval=settings.REDIS_HEALTH_CHECK_INTERVAL,
                    max_connections=settings.REDIS_MAX_CONNECTIONS,
                    decode_responses=True,
                    **(
                        {
                            "ssl_cert_reqs": "required",
                            "ssl_check_hostname": True,
                        }
                        if redis_url.startswith("rediss://")
                        else {}
                    ),
                )
                atexit.register(_close_redis_client)
    return _client


def get_redis_client() -> Redis:
    """Return the shared Redis client for short-lived application state."""
    return _get_redis_client()


def _close_redis_client() -> None:
    global _client
    if _client is not None:
        _client.close()
        _client = None


def cache_api_get(
    *,
    key_prefix: str,
    timeout: int | None = None,
    allowed_roles: frozenset[str] | None = None,
    staff_admin: bool = False,
) -> Callable[
    [
        Callable[Concatenate[ViewT, Request, P], Response]
    ],
    Callable[Concatenate[ViewT, Request, P], Response],
]:
    """Cache eligible successful responses after DRF authentication/permissions.

    Use only on explicitly approved view methods. Cache keys isolate users,
    roles, query parameters, and supported content-negotiation dimensions.
    """

    def decorate(
        view_method: Callable[Concatenate[ViewT, Request, P], Response],
    ) -> Callable[Concatenate[ViewT, Request, P], Response]:
        @wraps(view_method)
        def wrapped(
            self: ViewT,
            request: Request,
            *args: P.args,
            **kwargs: P.kwargs,
        ) -> Response:
            user = getattr(request, "user", None)
            role = getattr(user, "role", "")
            persistent_revision = None

            def finish_response(response: Response) -> Response:
                if persistent_revision is not None:
                    response["X-Dashboard-Cache-Revision"] = persistent_revision
                return _private_response(response)

            def run_live_view() -> Response:
                started_at = time.monotonic()
                try:
                    return view_method(self, request, *args, **kwargs)
                finally:
                    logger.info(
                        "api_response_duration",
                        extra={
                            "cache_endpoint": key_prefix,
                            "api_response_duration_ms": _elapsed_ms(started_at),
                        },
                    )

            if (
                not getattr(settings, "API_DASHBOARD_CACHE_ENABLED", True)
                or not getattr(user, "is_authenticated", False)
                or (allowed_roles is not None and role not in allowed_roles)
                or (
                    staff_admin
                    and role == "admin"
                    and not getattr(user, "is_staff", False)
                )
                or request.method != "GET"
                or _request_disables_caching(request)
            ):
                return finish_response(run_live_view())

            user_id = getattr(user, "pk", None)
            if user_id is None:
                user_id = getattr(user, "id", None)
            if user_id is None:
                return finish_response(run_live_view())

            generations, cache_available = _cache_generations(
                key_prefix,
                user_id,
            )
            if not cache_available:
                _log_cache_event("fallback", key_prefix)
                return finish_response(run_live_view())

            if key_prefix in PERSISTENT_REVISION_ENDPOINTS:
                persistent_revision = get_api_cache_revision(key_prefix, user_id)
                if persistent_revision is None:
                    _log_cache_event("fallback", key_prefix)
                    return finish_response(run_live_view())

            cache_key = _build_cache_key(
                request=request,
                key_prefix=key_prefix,
                user_id=user_id,
                role=role,
                is_staff=bool(getattr(user, "is_staff", False)),
                generations=generations,
                persistent_revision=persistent_revision,
            )
            cached_response, cache_available = _cache_get(
                cache_key,
                key_prefix,
                "read",
            )
            if not cache_available:
                _log_cache_event("fallback", key_prefix)
                return finish_response(run_live_view())
            response = _restore_response(cached_response)
            if cached_response is not None and response is None:
                _cache_delete(cache_key, key_prefix, "invalid_entry")
            if response is not None:
                _log_cache_event("hit", key_prefix)
                return finish_response(response)

            _log_cache_event("miss", key_prefix)
            lock_key = f"{cache_key}:fill-lock"
            lock_token = uuid4().hex
            acquired_fill_lock, cache_available = _cache_add(
                lock_key,
                lock_token,
                key_prefix,
            )
            if not cache_available:
                _log_cache_event("fallback", key_prefix)
                return finish_response(run_live_view())
            if not acquired_fill_lock:
                for _ in range(CACHE_FILL_WAIT_ATTEMPTS):
                    time.sleep(CACHE_FILL_WAIT_SECONDS)
                    cached_response, cache_available = _cache_get(
                        cache_key,
                        key_prefix,
                        "read_after_wait",
                    )
                    if not cache_available:
                        break
                    response = _restore_response(cached_response)
                    if cached_response is not None and response is None:
                        _cache_delete(cache_key, key_prefix, "invalid_entry")
                    if response is not None:
                        _log_cache_event("hit_after_wait", key_prefix)
                        return finish_response(response)

                _log_cache_event("fallback", key_prefix)
                return finish_response(run_live_view())

            try:
                # Another request may have filled the value after the first read.
                cached_response, cache_available = _cache_get(
                    cache_key,
                    key_prefix,
                    "read_after_lock",
                )
                if not cache_available:
                    _log_cache_event("fallback", key_prefix)
                    return finish_response(run_live_view())
                response = _restore_response(cached_response)
                if cached_response is not None and response is None:
                    _cache_delete(cache_key, key_prefix, "invalid_entry")
                if response is not None:
                    _log_cache_event("hit_after_lock", key_prefix)
                    return finish_response(response)

                response = run_live_view()
                if not _response_is_cacheable(response, request):
                    return finish_response(response)

                serialization_started_at = time.monotonic()
                try:
                    value = _serialize_response(response, request)
                except CACHE_SERIALIZATION_ERRORS as error:
                    _log_cache_failure(
                        key_prefix,
                        "serialization",
                        error,
                        serialization_started_at,
                    )
                    return finish_response(response)
                if value is None:
                    _log_cache_event("skip_oversized", key_prefix)
                    return finish_response(response)
                started_at = time.monotonic()
                try:
                    cache.set(
                        cache_key,
                        value,
                        timeout=(
                            timeout
                            if timeout is not None
                            else settings.API_DASHBOARD_CACHE_TTL_SECONDS
                        ),
                    )
                except CACHE_OPERATION_ERRORS as error:
                    _log_cache_failure(
                        key_prefix,
                        "write",
                        error,
                        started_at,
                    )
                    return finish_response(response)

                _log_cache_event(
                    "write",
                    key_prefix,
                    duration_ms=_elapsed_ms(started_at),
                )
                return finish_response(response)
            finally:
                _cache_release_lock(lock_key, lock_token, key_prefix)

        return wrapped

    return decorate


def _request_disables_caching(request: Request) -> bool:
    directives = request.headers.get("Cache-Control", "").lower()
    return "no-cache" in directives or "no-store" in directives


def _private_response(response: Response) -> Response:
    response["Cache-Control"] = "private, no-store"
    return response


def _build_cache_key(
    *,
    request: Request,
    key_prefix: str,
    user_id: object,
    role: str,
    is_staff: bool,
    generations: tuple[int, int],
    persistent_revision: str | None = None,
) -> str:
    query_params = getattr(request, "query_params", request.GET)
    query_parameters = sorted(
        (name, values)
        for name, values in query_params.lists()
    )
    vary_context: dict[str, object] = {
        "accept": request.headers.get("Accept", ""),
        "accept_language": request.headers.get("Accept-Language", ""),
        "language_code": getattr(request, "LANGUAGE_CODE", ""),
        "version": getattr(request, "version", None),
    }
    request_context = json.dumps(
        {
            "path": request.path,
            "query": query_parameters,
            "vary": vary_context,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    context_digest = hashlib.sha256(request_context.encode("utf-8")).hexdigest()
    revision_context = (
        f"persistent-revision:{persistent_revision}:"
        if persistent_revision is not None
        else ""
    )
    return (
        f"{settings.REDIS_KEY_PREFIX}:api-response:{key_prefix}:{CACHE_KEY_VERSION}:"
        f"global-generation:{generations[0]}:user:{user_id}:"
        f"user-generation:{generations[1]}:role:{role}:"
        f"staff:{int(is_staff)}:{revision_context}{context_digest}"
    )


def _cache_generations(
    key_prefix: str,
    user_id: object,
) -> tuple[tuple[int, int] | None, bool]:
    keys = (
        f"{settings.REDIS_KEY_PREFIX}:api-response-generation:"
        f"{key_prefix}:global",
        f"{settings.REDIS_KEY_PREFIX}:api-response-generation:"
        f"{key_prefix}:user:{user_id}",
    )
    started_at = time.monotonic()
    try:
        generations = cache.get_generations(list(keys))
    except CACHE_OPERATION_ERRORS as error:
        _log_cache_failure(key_prefix, "generation_read", error, started_at)
        return None, False
    if len(generations) != 2:
        error = ValueError("Redis returned an invalid cache generation count.")
        _log_cache_failure(key_prefix, "generation_read", error, started_at)
        return None, False
    _log_cache_event(
        "generation_read",
        key_prefix,
        duration_ms=_elapsed_ms(started_at),
    )
    return (generations[0], generations[1]), True


def _cache_get(
    cache_key: str,
    key_prefix: str,
    operation: str,
) -> tuple[object | None, bool]:
    started_at = time.monotonic()
    try:
        value = cache.get(cache_key)
    except CACHE_OPERATION_ERRORS as error:
        _log_cache_failure(key_prefix, operation, error, started_at)
        return None, False
    _log_cache_event(
        operation,
        key_prefix,
        duration_ms=_elapsed_ms(started_at),
    )
    return value, True


def _cache_add(
    cache_key: str,
    lock_token: str,
    key_prefix: str,
) -> tuple[bool, bool]:
    started_at = time.monotonic()
    try:
        acquired = cache.add(
            cache_key,
            lock_token,
            timeout=CACHE_FILL_LOCK_TIMEOUT_SECONDS,
        )
    except CACHE_OPERATION_ERRORS as error:
        _log_cache_failure(key_prefix, "lock", error, started_at)
        return False, False
    _log_cache_event(
        "lock_acquired" if acquired else "lock_wait",
        key_prefix,
        duration_ms=_elapsed_ms(started_at),
    )
    return acquired, True


def _cache_delete(
    cache_key: str,
    key_prefix: str,
    operation: str = "lock_release",
) -> None:
    started_at = time.monotonic()
    try:
        cache.delete(cache_key)
    except CACHE_OPERATION_ERRORS as error:
        _log_cache_failure(key_prefix, operation, error, started_at)
        return
    _log_cache_event(
        operation,
        key_prefix,
        duration_ms=_elapsed_ms(started_at),
    )


def _cache_release_lock(
    lock_key: str,
    lock_token: str,
    key_prefix: str,
) -> None:
    started_at = time.monotonic()
    try:
        cache.release_lock(lock_key, lock_token)
    except CACHE_OPERATION_ERRORS as error:
        _log_cache_failure(key_prefix, "lock_release", error, started_at)
        return
    _log_cache_event(
        "lock_release",
        key_prefix,
        duration_ms=_elapsed_ms(started_at),
    )


def _response_is_cacheable(response: object, request: Request) -> bool:
    if not isinstance(response, Response) or response.status_code != 200:
        return False
    if getattr(response, "streaming", False) or response.cookies:
        return False
    if response.has_header("Set-Cookie"):
        return False

    cache_control = response.get("Cache-Control", "").lower()
    if "no-store" in cache_control or "no-cache" in cache_control:
        return False

    response_content_type = response.get("Content-Type", "")
    renderer = getattr(request, "accepted_renderer", None)
    if renderer is not None:
        renderer_content_type = getattr(renderer, "media_type", "")
        if not _is_json_content_type(renderer_content_type):
            return False
        if (
            response_content_type
            and not response_content_type.lower().startswith("text/html")
            and not _is_json_content_type(response_content_type)
        ):
            return False
    elif (
        response_content_type
        and not response_content_type.lower().startswith("text/html")
        and not _is_json_content_type(response_content_type)
    ):
        return False

    vary_headers = {
        header.strip().lower()
        for header in response.get("Vary", "").split(",")
        if header.strip()
    }
    return not vary_headers.difference(SUPPORTED_VARY_HEADERS) and "*" not in vary_headers


def _is_json_content_type(content_type: str) -> bool:
    media_type = content_type.partition(";")[0].strip().lower()
    return media_type == "application/json" or media_type.endswith("+json")


def _serialize_response(
    response: Response,
    request: Request,
) -> dict[str, object] | None:
    renderer = getattr(request, "accepted_renderer", None) or JSONRenderer()
    rendered_body = renderer.render(
        response.data,
        accepted_media_type=getattr(request, "accepted_media_type", None),
        renderer_context={},
    )
    if len(rendered_body) > MAX_CACHE_RESPONSE_BYTES:
        return None

    response_content_type = response.get("Content-Type", "")
    headers: dict[str, str] = {}
    for header in RESPONSE_HEADERS_TO_CACHE:
        if header != "Content-Type" and response.has_header(header):
            headers[header] = response[header]
    if _is_json_content_type(response_content_type):
        headers["Content-Type"] = response_content_type
    elif renderer is not None:
        media_type = getattr(renderer, "media_type", "")
        if _is_json_content_type(media_type):
            headers["Content-Type"] = getattr(
                request,
                "accepted_media_type",
                media_type,
            )

    return {
        "version": CACHE_VALUE_VERSION,
        "data": response.data,
        "status": response.status_code,
        "headers": headers,
    }


def _restore_response(cached_response: object) -> Response | None:
    if not isinstance(cached_response, dict):
        return None
    if (
        cached_response.get("version") != CACHE_VALUE_VERSION
        or type(cached_response.get("status")) is not int
        or cached_response["status"] != 200
        or not isinstance(
            cached_response.get("data"),
            (dict, list, str, int, float, bool, type(None)),
        )
    ):
        return None

    headers = cached_response.get("headers", {})
    if not isinstance(headers, dict):
        return None
    safe_headers: dict[str, str] = {}
    for header, value in headers.items():
        if (
            not isinstance(header, str)
            or header not in RESPONSE_HEADERS_TO_CACHE
            or not isinstance(value, str)
            or "\r" in value
            or "\n" in value
        ):
            return None
        if header == "Content-Type" and not _is_json_content_type(value):
            return None
        if header == "Content-Language" and len(value) > 128:
            return None
        safe_headers[header] = value

    response = Response(
        cached_response["data"],
        status=cached_response["status"],
        headers=safe_headers,
    )
    response["Cache-Control"] = "private, no-store"
    return response


def _elapsed_ms(started_at: float) -> float:
    return round((time.monotonic() - started_at) * 1000, 2)


def _log_cache_event(
    event: str,
    endpoint: str,
    *,
    duration_ms: float | None = None,
) -> None:
    logger.info(
        "api_response_cache",
        extra={
            "cache_event": event,
            "cache_endpoint": endpoint,
            "cache_duration_ms": duration_ms,
        },
    )


def _log_cache_failure(
    endpoint: str,
    operation: str,
    error: Exception,
    started_at: float,
) -> None:
    logger.warning(
        "api_response_cache_failure",
        extra={
            "cache_event": "fallback",
            "cache_endpoint": endpoint,
            "cache_operation": operation,
            "cache_error_type": type(error).__name__,
            "cache_duration_ms": _elapsed_ms(started_at),
        },
    )
