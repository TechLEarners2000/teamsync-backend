from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from datetime import datetime
from typing import Dict, Any
from models import User, Task, ActivityEvent
from database import db


app = FastAPI(title="TeamSync Live Backend")


# Helper: Convert dicts to list for JSON
def to_list(d):
    return list(d.values())


# Helper: Safe JSON extractor
async def get_json(req: Request):
    try:
        return await req.json()
    except:
        return {}


@app.get("/")
def health():
    return {"status": "ok", "message": "TeamSync backend running"}


@app.post("/joinworkspace")
async def join_workspace(request: Request):
    data = await get_json(request)
    user_id = data.get("userId")
    name = data.get("name")
    email = data.get("email")

    if not user_id:
        return JSONResponse(status_code=400, content={"error": "userId required"})

    user = User(
        userId=user_id,
        name=name,
        email=email,
        joined_at=datetime.utcnow().isoformat() + "Z",
        room=None,
        status="idle"
    )

    db.users[user_id] = user.dict()

    event = ActivityEvent(
        time=datetime.utcnow().isoformat() + "Z",
        event_type="join_workspace",
        user_id=user_id,
        details={"name": name}
    )
    db.add_activity(event.dict())

    return {"message": f"{name} joined workspace", "user": user.dict()}


@app.post("/starttask")
async def start_task(request: Request):
    data = await get_json(request)
    user_id = data.get("userId")
    task_name = data.get("task")

    if not user_id or not task_name:
        return JSONResponse(status_code=400, content={"error": "Missing parameters"})

    task = Task(
        userId=user_id,
        task=task_name,
        started_at=datetime.utcnow().isoformat() + "Z",
        ended_at=None,
        progress=0
    )

    db.tasks[user_id] = task.dict()

    if user_id in db.users:
        db.users[user_id]["status"] = "working"

    event = ActivityEvent(
        time=datetime.utcnow().isoformat() + "Z",
        event_type="start_task",
        user_id=user_id,
        details={"task": task_name}
    )
    db.add_activity(event.dict())

    return {"message": f"Started task: {task_name}", "task": task.dict()}


@app.post("/endtask")
async def end_task(request: Request):
    data = await get_json(request)
    user_id = data.get("userId")

    if not user_id:
        return JSONResponse(status_code=400, content={"error": "userId required"})

    if user_id not in db.tasks:
        return JSONResponse(status_code=404, content={"error": "No active task"})

    db.tasks[user_id]["ended_at"] = datetime.utcnow().isoformat() + "Z"
    db.users[user_id]["status"] = "idle"

    event = ActivityEvent(
        time=datetime.utcnow().isoformat() + "Z",
        event_type="end_task",
        user_id=user_id,
        details={"task": db.tasks[user_id]["task"]}
    )
    db.add_activity(event.dict())

    return {"message": "Task ended", "task": db.tasks[user_id]}


@app.post("/progress")
async def update_progress(request: Request):
    data = await get_json(request)
    user_id = data.get("userId")
    progress = data.get("progress")

    if not user_id or progress is None:
        return JSONResponse(status_code=400, content={"error": "Missing parameters"})

    if user_id not in db.tasks:
        return JSONResponse(status_code=404, content={"error": "No active task"})

    db.tasks[user_id]["progress"] = int(progress)

    event = ActivityEvent(
        time=datetime.utcnow().isoformat() + "Z",
        event_type="update_progress",
        user_id=user_id,
        details={"task": db.tasks[user_id]["task"], "progress": progress}
    )
    db.add_activity(event.dict())

    return {"message": "Progress updated", "task": db.tasks[user_id]}


@app.post("/room/join")
async def join_room(request: Request):
    data = await get_json(request)
    user_id = data.get("userId")
    room = data.get("room")

    if not user_id or not room:
        return JSONResponse(status_code=400, content={"error": "Missing parameters"})

    db.users[user_id]["room"] = room

    event = ActivityEvent(
        time=datetime.utcnow().isoformat() + "Z",
        event_type="join_room",
        user_id=user_id,
        details={"room": room}
    )
    db.add_activity(event.dict())

    return {"message": f"Joined room {room}", "user": db.users[user_id]}


@app.post("/room/leave")
async def leave_room(request: Request):
    data = await get_json(request)
    user_id = data.get("userId")

    if not user_id:
        return JSONResponse(status_code=400, content={"error": "userId required"})

    old_room = db.users[user_id].get("room")
    db.users[user_id]["room"] = None

    event = ActivityEvent(
        time=datetime.utcnow().isoformat() + "Z",
        event_type="leave_room",
        user_id=user_id,
        details={"room": old_room}
    )
    db.add_activity(event.dict())

    return {"message": f"Left room {old_room}", "user": db.users[user_id]}


@app.get("/dashboard")
async def dashboard():
    return {
        "users": to_list(db.users),
        "tasks": to_list(db.tasks),
        "activity_feed": db.activity_feed[:50]
    }
