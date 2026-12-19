import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

import nbformat
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from ..core.config import expand_cors_origins, settings
from ..core.dependencies import get_current_user
from ..core.python_runtime import (
    PythonRuntimeUnavailable,
    WorkspaceFileTooLarge,
    python_kernel_manager,
)
from ..models.database import Conversation, PythonExecution, User, engine, get_db

router = APIRouter()
logger = logging.getLogger(__name__)
MAX_UPLOAD_SIZE = 128 * 1024 * 1024
ALLOWED_UPLOAD_EXTENSIONS = {".csv", ".xls", ".xlsx"}


def _accessible_conversation(db: DbSession, conversation_id: int, user: User) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if not conversation or (
        conversation.user_id != user.id and not settings.share_conversations_across_users
    ):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


def _owned_conversation(db: DbSession, conversation_id: int, user: User) -> Conversation:
    conversation = _accessible_conversation(db, conversation_id, user)
    if conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


def record_execution(
    conversation_id: int, result: dict[str, Any], source: str, language: str = "python"
) -> PythonExecution:
    with DbSession(engine) as db:
        record = PythonExecution(
            id=result["execution_id"],
            conversation_id=conversation_id,
            code=result["code"],
            status=result["status"],
            source=source,
            language=language,
            outputs=json.dumps(result["outputs"], ensure_ascii=False),
            error=result.get("error", ""),
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record


def _execution_response(record: PythonExecution) -> dict[str, Any]:
    return {
        "id": record.id,
        "code": record.code,
        "status": record.status,
        "source": record.source,
        "language": record.language,
        "outputs": json.loads(record.outputs),
        "error": record.error,
        "created_at": record.created_at.isoformat(),
    }


@router.get("/conversations/{conversation_id}/python/executions")
def executions(
    conversation_id: int,
    db: DbSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _accessible_conversation(db, conversation_id, user)
    records = db.scalars(
        select(PythonExecution)
        .where(
            PythonExecution.conversation_id == conversation_id,
            PythonExecution.source == "assistant",
        )
        .order_by(PythonExecution.created_at.asc())
    ).all()
    return [_execution_response(record) for record in records]


@router.post("/conversations/{conversation_id}/python/files")
async def upload_python_file(
    conversation_id: int,
    file: UploadFile = File(...),
    db: DbSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _owned_conversation(db, conversation_id, user)
    filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if Path(filename).suffix.lower() not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(status_code=415, detail="Upload a CSV or Excel (.xls, .xlsx) file")
    data = await file.read(MAX_UPLOAD_SIZE + 1)
    if not data or len(data) > MAX_UPLOAD_SIZE:
        raise HTTPException(status_code=413, detail="Files must be 128 MB or smaller")
    try:
        path = await asyncio.to_thread(
            python_kernel_manager.upload_file, user.id, conversation_id, filename, data
        )
    except PythonRuntimeUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    return {"filename": filename, "path": path}


@router.get("/conversations/{conversation_id}/python/files/download")
async def download_python_file(
    conversation_id: int,
    path: str,
    db: DbSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _owned_conversation(db, conversation_id, user)
    try:
        filename, content = await asyncio.to_thread(
            python_kernel_manager.read_workspace_file,
            user.id,
            conversation_id,
            path,
        )
    except PythonRuntimeUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except WorkspaceFileTooLarge as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/conversations/{conversation_id}/python/notebook")
def export_notebook(
    conversation_id: int,
    db: DbSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _accessible_conversation(db, conversation_id, user)
    records = db.scalars(
        select(PythonExecution)
        .where(
            PythonExecution.conversation_id == conversation_id,
            PythonExecution.source == "assistant",
            PythonExecution.language == "python",
        )
        .order_by(PythonExecution.created_at.asc())
    ).all()
    cells = []
    for index, record in enumerate(records, start=1):
        outputs = json.loads(record.outputs)
        notebook_outputs = []
        for output in outputs:
            if output["output_type"] == "stream":
                notebook_outputs.append(nbformat.v4.new_output(
                    "stream", name=output.get("name", "stdout"), text=output.get("text", "")
                ))
            elif output["output_type"] == "error":
                notebook_outputs.append(nbformat.v4.new_output(
                    "error", ename=output.get("ename", "Error"), evalue=output.get("evalue", ""),
                    traceback=output.get("traceback", []),
                ))
            else:
                notebook_outputs.append(nbformat.v4.new_output(
                    output["output_type"], data=output.get("data", {}),
                    metadata=output.get("metadata", {}),
                    **({"execution_count": output.get("execution_count")} if output["output_type"] == "execute_result" else {}),
                ))
        cells.append(nbformat.v4.new_code_cell(
            record.code, execution_count=index, outputs=notebook_outputs
        ))
    notebook = nbformat.v4.new_notebook(
        cells=cells,
        metadata={"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
    )
    content = nbformat.writes(notebook)
    return Response(
        content=content,
        media_type="application/x-ipynb+json",
        headers={"Content-Disposition": f'attachment; filename="vesper-{conversation_id}.ipynb"'},
    )


@router.websocket("/conversations/{conversation_id}/python/ws")
async def python_websocket(
    websocket: WebSocket,
    conversation_id: int,
):
    origin = websocket.headers.get("origin", "")
    allowed_origins = expand_cors_origins(settings.cors_origins)
    if origin not in allowed_origins:
        await websocket.close(code=4403)
        return
    await websocket.accept()
    try:
        auth_message = await asyncio.wait_for(websocket.receive_json(), timeout=10)
        if not isinstance(auth_message, dict):
            await websocket.close(code=4401)
            return
        token = auth_message.get("token")
        if auth_message.get("action") != "authenticate" or not isinstance(token, str):
            await websocket.close(code=4401)
            return
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        user_id = int(payload["sub"])
    except (JWTError, KeyError, TypeError, ValueError):
        await websocket.close(code=4401)
        return
    except asyncio.TimeoutError:
        await websocket.close(code=4401)
        return
    with DbSession(engine) as db:
        authenticated_user = db.get(User, user_id)
        conversation = db.get(Conversation, conversation_id)
        if (
            not authenticated_user
            or not conversation
            or (
                conversation.user_id != user_id
                and not settings.share_conversations_across_users
            )
        ):
            await websocket.close(code=4404)
            return
        owner_id = conversation.user_id

    await websocket.send_json({"type": "authenticated"})
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    loop = asyncio.get_running_loop()
    python_kernel_manager.subscribe(owner_id, conversation_id, queue, loop)

    try:
        while True:
            receive_task = asyncio.create_task(websocket.receive_json())
            event_task = asyncio.create_task(queue.get())
            done, pending = await asyncio.wait(
                {receive_task, event_task}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            if event_task in done:
                await websocket.send_json(event_task.result())
            if receive_task in done:
                message = receive_task.result()
                if not isinstance(message, dict):
                    await websocket.send_json({
                        "type": "runtime_error", "message": "Python session messages must be JSON objects.",
                    })
                    continue
                action = message.get("action")
                if action == "execute":
                    await websocket.send_json({
                        "type": "runtime_error",
                        "message": "Python execution is available to Vesper's AI only.",
                    })
                elif action in {
                    "interrupt", "restart", "cleanup", "terminal",
                    "internet_access",
                } and user_id != owner_id:
                    await websocket.send_json({
                        "type": "runtime_error",
                        "message": "Only the conversation owner can manage its Python session.",
                    })
                elif action == "terminal":
                    request_id = message.get("request_id")
                    command = message.get("command")
                    if not isinstance(request_id, str) or not isinstance(command, str):
                        await websocket.send_json({
                            "type": "runtime_error",
                            "message": "Terminal requests need a request ID and command.",
                        })
                        continue
                    await websocket.send_json({
                        "type": "terminal_started",
                        "request_id": request_id,
                        "command": command,
                    })
                    try:
                        output = await asyncio.to_thread(
                            python_kernel_manager.execute_terminal_command,
                            owner_id,
                            conversation_id,
                            command,
                        )
                        await websocket.send_json({
                            "type": "terminal_output",
                            "request_id": request_id,
                            **output,
                        })
                    except (PythonRuntimeUnavailable, ValueError) as error:
                        await websocket.send_json({
                            "type": "terminal_output",
                            "request_id": request_id,
                            "stdout": "",
                            "stderr": str(error),
                            "exit_code": 2,
                            "timed_out": False,
                            "truncated": False,
                        })
                elif action == "internet_status":
                    try:
                        enabled = await asyncio.to_thread(
                            python_kernel_manager.internet_access_enabled,
                            owner_id,
                            conversation_id,
                        )
                        await websocket.send_json({
                            "type": "internet_access_status",
                            "enabled": enabled,
                        })
                    except PythonRuntimeUnavailable as error:
                        await websocket.send_json({
                            "type": "runtime_error",
                            "message": str(error),
                        })
                elif action == "internet_access":
                    enabled = message.get("enabled")
                    if not isinstance(enabled, bool):
                        await websocket.send_json({
                            "type": "runtime_error",
                            "message": "Internet access must be enabled or disabled.",
                        })
                        continue
                    try:
                        current = await asyncio.to_thread(
                            python_kernel_manager.set_internet_access,
                            owner_id,
                            conversation_id,
                            enabled,
                        )
                        await websocket.send_json({
                            "type": "internet_access_status",
                            "enabled": current,
                        })
                    except (PythonRuntimeUnavailable, ValueError) as error:
                        await websocket.send_json({
                            "type": "runtime_error",
                            "message": str(error),
                        })
                elif action == "interrupt":
                    try:
                        await asyncio.to_thread(
                            python_kernel_manager.interrupt, owner_id, conversation_id
                        )
                        await websocket.send_json({"type": "interrupted"})
                    except PythonRuntimeUnavailable as error:
                        await websocket.send_json({"type": "runtime_error", "message": str(error)})
                elif action == "restart":
                    try:
                        await asyncio.to_thread(
                            python_kernel_manager.restart, owner_id, conversation_id
                        )
                        await websocket.send_json({"type": "restarted"})
                    except PythonRuntimeUnavailable as error:
                        await websocket.send_json({"type": "runtime_error", "message": str(error)})
                elif action == "cleanup":
                    try:
                        await asyncio.to_thread(
                            python_kernel_manager.remove_conversation_for_user_action,
                            owner_id, conversation_id,
                        )
                        await websocket.send_json({"type": "cleaned"})
                    except PythonRuntimeUnavailable as error:
                        await websocket.send_json({"type": "runtime_error", "message": str(error)})
                else:
                    await websocket.send_json({
                        "type": "runtime_error", "message": "Unknown Python session action.",
                    })
    except WebSocketDisconnect:
        pass
    finally:
        python_kernel_manager.unsubscribe(owner_id, conversation_id, queue, loop)


def execute_tool_code(owner_id: int, conversation_id: int, code: str) -> dict[str, Any]:
    return execute_tool_code_for_language(owner_id, conversation_id, code, "python")


def execute_tool_r_code(owner_id: int, conversation_id: int, code: str) -> dict[str, Any]:
    return execute_tool_code_for_language(owner_id, conversation_id, code, "r")


def execute_tool_code_for_language(
    owner_id: int, conversation_id: int, code: str, language: str
) -> dict[str, Any]:
    execution_id = str(uuid.uuid4())
    try:
        result = python_kernel_manager.execute(
            owner_id, conversation_id, code, execution_id, source="assistant",
            language=language,
        )
    except Exception as error:
        logger.exception("%s kernel tool execution failed", language.upper())
        result = {
            "execution_id": execution_id,
            "code": code,
            "source": "assistant",
            "language": language,
            "status": "error",
            "outputs": [],
            "error": str(error),
        }
        python_kernel_manager.publish(owner_id, conversation_id, {
            "type": "started", "execution_id": execution_id, "code": code,
            "source": "assistant", "language": language,
        })
        python_kernel_manager.publish(owner_id, conversation_id, {"type": "complete", **result})
    record = record_execution(
        conversation_id, result, source="assistant", language=language
    )
    python_kernel_manager.publish(owner_id, conversation_id, {
        "type": "stored", "execution": _execution_response(record),
    })
    return result
