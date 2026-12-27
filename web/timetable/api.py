"""HTTP API and MCP server over the operations in tools.py.

Both accept only access keys in the Authorization header, never browser sessions,
so other sites cannot use a signed-in person's cookies.
"""

import hashlib
import json
import logging
import secrets

from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import tools
from .models import AccessKey

log = logging.getLogger(__name__)
MAX_BODY = 1_000_000
PREFIX = "lad_"

INSTRUCTIONS = """LAD builds a weekly school timetable. Names and messages are in Ukrainian.
Workload says what must be taught; the draft says when and where; publishing makes a copy that people see.
Start with get_overview. After changing data, run start_generation and poll get_overview, or place lessons one by one with find_places and place_lesson.
Draft changes can be undone with undo; changes to reference data cannot. Do not publish unless the person asks for it."""


def digest(key: str) -> str:
    # Keys are 256 random bits, so a fast hash is enough.
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(user, name, level, expires) -> str:
    key = PREFIX + secrets.token_urlsafe(32)
    AccessKey.objects.create(user=user, name=name, level=level, expires=expires, digest=digest(key))
    return key


def authenticate(request) -> AccessKey | None:
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not key:
        return None
    found = AccessKey.objects.select_related("user").filter(digest=digest(key.strip())).first()
    now = timezone.now()
    if found is None or (found.expires and found.expires <= now):
        return None
    if not (found.user.is_active and found.user.can_schedule):
        return None
    if found.last_used is None or now - found.last_used > timezone.timedelta(minutes=1):
        AccessKey.objects.filter(pk=found.pk).update(last_used=now)
    return found


def _unauthorized():
    response = JsonResponse({"error": "A valid access key is required: Authorization: Bearer lad_..."}, status=401)
    response["WWW-Authenticate"] = "Bearer"
    return response


def _body(request):
    if len(request.body) > MAX_BODY:
        raise ValueError("The request is too large")
    return json.loads(request.body or b"{}")


# --- HTTP API ---------------------------------------------------------------------


@csrf_exempt
def operation(request, name):
    key = authenticate(request)
    if key is None:
        return _unauthorized()
    if name not in tools.TOOLS:
        return JsonResponse({"error": f"Unknown operation: {name}"}, status=404)
    if request.method != "POST":
        return HttpResponse(status=405, headers={"Allow": "POST"})
    if tools.TOOLS[name].level > key.level:
        return JsonResponse({"error": "This access key does not permit this operation."}, status=403)
    try:
        arguments = _body(request)
    except (ValueError, RecursionError):
        return JsonResponse({"error": "The body must be a JSON object of at most 1 MB."}, status=400)
    try:
        return JsonResponse(tools.call(name, arguments, key.user, key.level))
    except tools.ToolError as error:
        return JsonResponse({"error": str(error)}, status=422)


def openapi(request):
    """Description of the API; it holds no school data, so no key is needed."""
    def path(t):
        return {"post": {
            "operationId": t.name, "summary": t.description.split(". ")[0].split("\n")[0], "description": t.description,
            "x-access-level": tools.AccessKey.Level(t.level).name,
            "requestBody": {"required": bool(t.schema["required"]), "content": {"application/json": {"schema": t.schema}}},
            "responses": {
                "200": {"description": "Done", "content": {"application/json": {"schema": {"type": "object"}}}},
                **{code: {"$ref": "#/components/responses/Error"} for code in ("400", "401", "403", "422")},
            },
        }}
    return JsonResponse({
        "openapi": "3.1.0",
        "info": {"title": "LAD API", "version": "1", "description": INSTRUCTIONS},
        "servers": [{"url": request.build_absolute_uri("/api/v1")}],
        "security": [{"key": []}],
        "paths": {f"/{t.name}": path(t) for t in tools.TOOLS.values()},
        "components": {
            "securitySchemes": {"key": {"type": "http", "scheme": "bearer"}},
            "responses": {"Error": {"description": "Refused, with the reason", "content": {"application/json": {
                "schema": {"type": "object", "properties": {"error": {"type": "string"}}}}}}},
        },
    })


# --- MCP: Streamable HTTP transport, stateless, plain JSON answers ------------------

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _mcp_tool(t):
    read_only = t.level == tools.READ
    return {
        "name": t.name, "description": t.description, "inputSchema": t.schema,
        "annotations": {"readOnlyHint": read_only, "destructiveHint": t.destructive, "openWorldHint": False},
    }


def _mcp_call(params, key):
    name, arguments = params.get("name"), params.get("arguments") or {}
    if name not in tools.TOOLS:
        raise RpcError(-32602, f"Unknown tool: {name}")
    try:
        # A tool that fails half-way must not leave part of its changes.
        with transaction.atomic():
            result = tools.call(name, arguments, key.user, key.level)
    except tools.ToolError as error:
        return {"content": [{"type": "text", "text": str(error)}], "isError": True}
    return {
        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
        "structuredContent": result, "isError": False}


def _mcp_answer(message, key):
    method, params = message.get("method"), message.get("params") or {}
    if not isinstance(params, dict):
        raise RpcError(-32602, "params must be an object")
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return {
            "protocolVersion": wanted if wanted in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {}}, "serverInfo": {"name": "lad", "title": "LAD", "version": "1"},
            "instructions": INSTRUCTIONS}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [_mcp_tool(t) for t in tools.available(key.level)]}
    if method == "tools/call":
        return _mcp_call(params, key)
    raise RpcError(-32601, f"Method not found: {method}")


@csrf_exempt
def mcp(request):
    # A browser page on another site must not reach a server on this computer (DNS rebinding).
    origin = request.headers.get("Origin")
    if origin and origin != f"{request.scheme}://{request.get_host()}":
        return JsonResponse({"error": "Origin is not allowed"}, status=403)
    key = authenticate(request)
    if key is None:
        return _unauthorized()
    if request.method != "POST":
        return HttpResponse(status=405, headers={"Allow": "POST"})
    if request.headers.get("MCP-Protocol-Version", VERSIONS[0]) not in VERSIONS:
        return JsonResponse({"error": "Unsupported MCP-Protocol-Version"}, status=400)

    def error(code, text, id=None, status=200):
        return JsonResponse({"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": text}}, status=status)

    try:
        message = _body(request)
    except (ValueError, RecursionError):
        return error(-32700, "Invalid JSON", status=400)
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return error(-32600, "Expected one JSON-RPC 2.0 message", status=400)
    if "id" not in message or "method" not in message:
        return HttpResponse(status=202)  # Notifications and responses need no answer.
    try:
        return JsonResponse({"jsonrpc": "2.0", "id": message["id"], "result": _mcp_answer(message, key)})
    except RpcError as problem:
        return error(problem.code, str(problem), message["id"])
    except Exception:
        log.exception("MCP request failed")
        return error(-32603, "Internal error", message["id"])
