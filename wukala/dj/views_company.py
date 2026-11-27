"""Django views for clients, ideas inbox, queue, and schedules (D4).

Thin wrappers over CompanyOps - same shapes as the legacy server.
"""
from __future__ import annotations

from django.http import JsonResponse

from .context import CTX
from .views_runs import _json_body


def clients_collection(request):
    ops = CTX.ops
    if request.method == "POST":
        data = _json_body(request)
        if data is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        if not str(data.get("name", "")).strip():
            return JsonResponse({"error": "name is required"}, status=400)
        return JsonResponse(ops.save_client(data), status=201)
    return JsonResponse({"clients": ops.list_clients()})


def client_delete(request, cid: str):
    if not CTX.ops.delete_client(cid):
        return JsonResponse({"error": "not found"}, status=404)
    return JsonResponse({"ok": True})


def ideas_collection(request):
    ops = CTX.ops
    if request.method == "POST":
        data = _json_body(request)
        if data is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        item = ops.add_idea(data)
        if not item:
            return JsonResponse({"error": "text is required"}, status=400)
        return JsonResponse(item, status=201)
    return JsonResponse({"ideas": ops.list_ideas()})


def idea_delete(request, idea_id: str):
    if not CTX.ops.delete_idea(idea_id):
        return JsonResponse({"error": "not found"}, status=404)
    return JsonResponse({"ok": True})


def idea_start(request, idea_id: str):
    run_id = CTX.ops.start_idea(idea_id)
    if not run_id:
        return JsonResponse({"error": "idea not found or already started"}, status=409)
    return JsonResponse({"ok": True, "id": run_id})


def queue_collection(request):
    ops = CTX.ops
    if request.method == "POST":
        data = _json_body(request)
        if data is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        item = ops.enqueue(data)
        if not item:
            return JsonResponse({"error": "idea is required"}, status=400)
        return JsonResponse(item, status=201)
    return JsonResponse({"queue": ops.list_queue()})


def queue_delete(request, qid: str):
    if not CTX.ops.dequeue(qid):
        return JsonResponse({"error": "not queued anymore"}, status=409)
    return JsonResponse({"ok": True})


def schedules_collection(request):
    ops = CTX.ops
    if request.method == "POST":
        data = _json_body(request)
        if data is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        item = ops.save_schedule(data)
        if not item:
            return JsonResponse(
                {"error": "idea is required and every_minutes must be 1-10080"},
                status=400,
            )
        return JsonResponse(item, status=201)
    return JsonResponse({"schedules": ops.list_schedules()})


def schedule_delete(request, sid: str):
    if not CTX.ops.delete_schedule(sid):
        return JsonResponse({"error": "not found"}, status=404)
    return JsonResponse({"ok": True})
