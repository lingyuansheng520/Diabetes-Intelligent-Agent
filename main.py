import asyncio
import json
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Optional

import aiosqlite
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, Field


PROJECT_ROOT = Path(__file__).resolve().parent
AGENT_DIR = PROJECT_ROOT / "Agent"
UPLOAD_DIR = PROJECT_ROOT / "uploads"
INTERRUPT_SEPARATOR = "\n--INTERRUPT--\n"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from Agent.paths import CHECKPOINT_DB_PATH, DB_PATH  # noqa: E402
from Agent.vision_api import analyze_food_image  # noqa: E402


class ChatRequest(BaseModel):
    user_id: str = Field(..., description="WeChat openid/unionid, used as LangGraph thread_id")
    message: str
    image_url: Optional[str] = None


class ConfirmRequest(BaseModel):
    user_id: str
    action: str = Field(..., description="'approve' or 'modify'")


class GlucoseLogRequest(BaseModel):
    user_id: str
    value: float = Field(..., gt=0, description="Blood glucose in mmol/L")
    category: str = Field(..., description="Meal timing, e.g. 餐前 / 餐后")


class VisionAnalyzeRequest(BaseModel):
    user_id: str
    image_url: str = Field(..., description="Uploaded image URL, e.g. http://127.0.0.1:8000/uploads/xxx.jpg")


def build_config(user_id: str) -> dict:
    return {"configurable": {"thread_id": user_id, "user_id": user_id}}


async def _init_graph(app: FastAPI) -> None:
    try:
        from Agent.health_agent import builder  # noqa: WPS433

        app.state.graph = builder.compile(checkpointer=app.state.checkpointer)
        print("[Gateway] LangGraph ready.")
    except Exception as exc:
        print(f"[Gateway] LangGraph init failed: {exc}")


async def get_graph(app: FastAPI):
    if app.state.graph is None:
        await app.state.graph_init_task
    if app.state.graph is None:
        raise HTTPException(status_code=503, detail="Agent graph is still starting, please retry.")
    return app.state.graph


async def insert_glucose_log(user_id: str, value: float, category: str) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT INTO glucose_logs (user_id, value, category, log_time, notes) VALUES (?, ?, ?, ?, ?)",
            (user_id, value, category, now, ""),
        )
        await conn.commit()
    return f"成功写入数据库：{category}血糖 {value}"


async def query_glucose_stats(user_id: str, days: int) -> dict:
    """Aggregate glucose values for the last 24 hours (days=1) or N calendar days."""
    if days == 1:
        since_modifier = "-24 hours"
        period = "24h"
    else:
        since_modifier = f"-{days} days"
        period = f"{days}d"

    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            """
            SELECT value FROM glucose_logs
            WHERE user_id = ? AND datetime(log_time) >= datetime('now', ?)
            """,
            (user_id, since_modifier),
        )
        rows = await cursor.fetchall()

    values = [float(row[0]) for row in rows]
    if not values:
        return {
            "period": period,
            "count": 0,
            "average": None,
            "max": None,
            "min": None,
        }

    return {
        "period": period,
        "count": len(values),
        "average": round(sum(values) / len(values), 2),
        "max": round(max(values), 2),
        "min": round(min(values), 2),
    }


def format_trend_datetime(log_time: str) -> str:
    """Format DB log_time as MM-DD HH:mm for chart labels."""
    raw = (log_time or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(raw, fmt).strftime("%m-%d %H:%M")
        except ValueError:
            continue
    return raw


async def query_glucose_trends(user_id: str) -> dict:
    """Return ascending glucose readings from the last 7 days."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cursor = await conn.execute(
            """
            SELECT value, log_time FROM glucose_logs
            WHERE user_id = ? AND datetime(log_time) >= datetime('now', '-7 days')
            ORDER BY datetime(log_time) ASC
            """,
            (user_id,),
        )
        rows = await cursor.fetchall()

    dates = []
    values = []
    for value, log_time in rows:
        values.append(float(value))
        dates.append(format_trend_datetime(log_time))
    return {"dates": dates, "values": values}


def extract_text(content) -> str:
    """Only stream model text chunks; ignore tool-call metadata chunks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text", ""))
        return "".join(parts)
    return ""


def format_message(message) -> Optional[dict]:
    if isinstance(message, HumanMessage):
        role = "user"
    elif isinstance(message, AIMessage):
        role = "assistant"
    elif isinstance(message, ToolMessage):
        # Tool messages are internal implementation detail for the Mini Program chat UI.
        return None
    else:
        return None

    content = message.content
    if isinstance(content, list):
        text_parts = []
        image_urls = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                text_parts.append(item.get("text", ""))
            elif item.get("type") == "image_url":
                image_value = item.get("image_url")
                if isinstance(image_value, dict):
                    image_urls.append(image_value.get("url"))
                else:
                    image_urls.append(image_value)
        content = "\n".join(part for part in text_parts if part)
        result = {"role": role, "content": content}
        if image_urls:
            result["image_urls"] = [url for url in image_urls if url]
        return result

    return {"role": role, "content": str(content)}


async def get_interrupt_payload(graph, config: dict) -> Optional[dict]:
    snapshot = await graph.aget_state(config)
    for task in snapshot.tasks:
        for intr in task.interrupts:
            value = intr.value or {}
            details = value.get("details") if isinstance(value, dict) else None
            return {
                "type": "interrupt",
                "action": value.get("action") if isinstance(value, dict) else None,
                "question": value.get("question") if isinstance(value, dict) else None,
                "proposed_record": details or (snapshot.values or {}).get("pending_record"),
            }
    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(UPLOAD_DIR.mkdir, parents=True, exist_ok=True)
    saver_cm = AsyncSqliteSaver.from_conn_string(CHECKPOINT_DB_PATH)
    checkpointer = await saver_cm.__aenter__()
    app.state.checkpointer = checkpointer
    app.state._saver_cm = saver_cm
    app.state.graph = None
    app.state.graph_init_task = asyncio.create_task(_init_graph(app))
    print("[Gateway] FastAPI ready (stats/logs/vision available immediately).")
    try:
        yield
    finally:
        if not app.state.graph_init_task.done():
            app.state.graph_init_task.cancel()
        await saver_cm.__aexit__(None, None, None)


app = FastAPI(title="Diabetes Agent WeChat Gateway", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")


def _extract_message_text(message) -> str:
    if message is None:
        return ""
    content = getattr(message, "content", message)
    return extract_text(content)


@app.post("/vision/analyze")
async def vision_analyze(req: VisionAnalyzeRequest):
    """Run Doubao vision only (for diet page). Avoids text model asking for desktop file paths."""
    try:
        image_url = (req.image_url or "").strip()
        if not image_url:
            raise HTTPException(status_code=400, detail="image_url is required")

        result = await analyze_food_image(image_url)
        return {
            "ok": True,
            "user_id": req.user_id,
            "vision_result": result.get("vision_result") or {},
            "summary": result.get("summary") or "",
        }
    except HTTPException:
        raise
    except Exception as exc:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})


@app.post("/chat")
async def chat(req: ChatRequest):
    try:
        graph = await get_graph(app)
        config = build_config(req.user_id)
        user_text = req.message.strip()
        image_url = (req.image_url or "").strip()

        graph_input = {"messages": [HumanMessage(content=user_text)], "image_url": image_url}
        if image_url:
            # Force re-run vision when a new image is uploaded (avoid stale checkpoint vision_result).
            graph_input["vision_result"] = {}

        async def event_stream():
            vision_text_sent = False
            try:
                async for event in graph.astream_events(
                    graph_input,
                    config=config,
                    version="v2",
                ):
                    event_name = event.get("event")
                    metadata = event.get("metadata") or {}
                    node_name = metadata.get("langgraph_node") or event.get("name") or ""

                    if event_name == "on_chat_model_stream":
                        chunk = event.get("data", {}).get("chunk")
                        text = extract_text(getattr(chunk, "content", ""))
                        if text:
                            yield text

                    elif event_name == "on_chain_end" and node_name == "vision_workflow":
                        output = event.get("data", {}).get("output") or {}
                        for message in output.get("messages") or []:
                            if isinstance(message, AIMessage):
                                text = _extract_message_text(message)
                                if text:
                                    vision_text_sent = True
                                    yield text

                if image_url and not vision_text_sent:
                    snapshot = await graph.aget_state(config)
                    values = snapshot.values or {}
                    for message in reversed(values.get("messages") or []):
                        if isinstance(message, AIMessage):
                            text = _extract_message_text(message)
                            if text and "【图片识别结果】" in text:
                                yield text
                                break

                interrupt_payload = await get_interrupt_payload(graph, config)
                if interrupt_payload:
                    yield INTERRUPT_SEPARATOR + json.dumps(interrupt_payload, ensure_ascii=False)
            except Exception as exc:
                yield INTERRUPT_SEPARATOR + json.dumps(
                    {"type": "error", "message": str(exc)},
                    ensure_ascii=False,
                )

        return StreamingResponse(event_stream(), media_type="text/plain; charset=utf-8")
    except Exception as exc:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})


@app.post("/confirm")
async def confirm(req: ConfirmRequest):
    try:
        graph = await get_graph(app)
        config = build_config(req.user_id)
        action = req.action.lower().strip()
        if action not in {"approve", "modify"}:
            raise HTTPException(status_code=400, detail="action must be 'approve' or 'modify'")

        signal = "approve" if action == "approve" else "reject"
        # Keep an explicit state marker for the Mini Program/debugger, then resume the interrupt.
        await graph.aupdate_state(config, {"record_decision": action})
        result = await graph.ainvoke(Command(resume={"signal": signal}), config=config)
        final_message = result["messages"][-1].content if result.get("messages") else ""
        return {"ok": True, "action": action, "message": final_message}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    try:
        await asyncio.to_thread(UPLOAD_DIR.mkdir, parents=True, exist_ok=True)

        suffix = Path(file.filename or "").suffix or ".jpg"
        filename = f"{uuid.uuid4().hex}{suffix}"
        target_path = UPLOAD_DIR / filename

        data = await file.read()
        await asyncio.to_thread(target_path.write_bytes, data)

        return {"ok": True, "url": f"/uploads/{filename}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.post("/logs/glucose")
async def log_glucose(req: GlucoseLogRequest):
    """Save a glucose reading directly to SQLite (no Agent graph)."""
    try:
        message = await insert_glucose_log(req.user_id, req.value, req.category.strip())
        return {"ok": True, "message": message}
    except Exception as exc:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})


@app.get("/logs/trends/{user_id}")
async def glucose_trends(user_id: str):
    """Return last-7-day glucose series for charts (dates + values)."""
    try:
        trends = await query_glucose_trends(user_id)
        return {"ok": True, "user_id": user_id, **trends}
    except Exception as exc:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})


@app.get("/stats/{user_id}")
async def glucose_stats(user_id: str, days: int = Query(1, ge=1, le=30, description="1=last 24h, 7=last 7 days")):
    """Return average, max, and min glucose for a user over a recent window."""
    try:
        stats = await query_glucose_stats(user_id, days)
        return {"ok": True, "user_id": user_id, **stats}
    except Exception as exc:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})


@app.get("/history/{user_id}")
async def history(user_id: str):
    try:
        graph = await get_graph(app)
        snapshot = await graph.aget_state(build_config(user_id))
        raw_messages = (snapshot.values or {}).get("messages", [])
        messages = []
        for message in raw_messages:
            formatted = format_message(message)
            if formatted:
                messages.append(formatted)
        return {"ok": True, "user_id": user_id, "messages": messages}
    except Exception as exc:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})


@app.get("/health")
async def health():
    return {"ok": True}
