from fastapi import FastAPI, APIRouter, HTTPException, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict, EmailStr
from typing import Optional
import uuid
from datetime import datetime, timezone, timedelta
import secrets
from passlib.context import CryptContext
from jose import JWTError, jwt

# -------------------------
# Environment & Config
# -------------------------

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

# MongoDB connection
mongo_url = os.environ["MONGO_URL"]
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ["DB_NAME"]]

# Security
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()

# Do NOT generate random secret in production – force env var
if not os.environ.get("JWT_SECRET_KEY"):
    raise Exception("JWT_SECRET_KEY is required in environment variables")

SECRET_KEY = os.environ["JWT_SECRET_KEY"]
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24  # 24 hours

# Create the main app without a prefix
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

# -------------------------
# Models
# -------------------------

# Auth Models
class AuthUser(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    email: EmailStr
    hashed_password: str
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class SignupRequest(BaseModel):
    name: str
    email: EmailStr
    password: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str
    user: dict


# Room Models
class Room(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8].upper())
    name: str
    hashed_password: str
    creator_id: str
    creator_name: str
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    active_members: int = 0


class CreateRoomRequest(BaseModel):
    name: str
    password: str


class JoinRoomRequest(BaseModel):
    room_id: str
    password: str


# User Models (workspace session)
class User(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    auth_user_id: str
    room_id: str
    name: str
    email: str
    status: str = "online"
    current_task: Optional[str] = None
    task_start_time: Optional[str] = None
    progress: int = 0
    workspace_room: str = "lobby"
    joined_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


# Task Models
class Task(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    room_id: str
    user_id: str
    user_name: str
    task_name: str
    start_time: str
    end_time: Optional[str] = None
    duration: Optional[int] = None
    progress: int = 0
    workspace_room: str = "lobby"


class TaskStart(BaseModel):
    task_name: str


class TaskProgress(BaseModel):
    progress: int


# Activity Models
class Activity(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    room_id: str
    user_id: str
    user_name: str
    action: str
    task_name: Optional[str] = None
    progress: Optional[int] = None
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    workspace_room: Optional[str] = None


# Workspace Room Models
class WorkspaceRoom(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    name: str
    description: str
    icon: str


class WorkspaceRoomJoin(BaseModel):
    workspace_room_id: str


# -------------------------
# Auth Utilities
# -------------------------

def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password):
    return pwd_context.hash(password)


def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        token = credentials.credentials
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    user = await db.auth_users.find_one({"id": user_id}, {"_id": 0})
    if user is None:
        raise credentials_exception
    return user


# -------------------------
# Workspace Rooms Init
# -------------------------

async def init_workspace_rooms():
    """
    Ensure all default workspace rooms exist.
    """
    required_rooms = [
        {
            "id": "lobby",
            "name": "Lobby",
            "description": "Main workspace",
            "icon": "home",
        },
        {
            "id": "code-room",
            "name": "Code Room",
            "description": "Active development",
            "icon": "code",
        },
        {
            "id": "bugfix-room",
            "name": "Bug Fix Room",
            "description": "Fixing issues",
            "icon": "bug",
        },
        {
            "id": "review-room",
            "name": "Review Room",
            "description": "Code reviews",
            "icon": "eye",
        },
        {
            "id": "docs-room",
            "name": "Documentation",
            "description": "Writing docs",
            "icon": "file-text",
        },
    ]

    existing = await db.workspace_rooms.find({}, {"_id": 0, "id": 1}).to_list(100)
    existing_ids = {r["id"] for r in existing}

    missing_rooms = [r for r in required_rooms if r["id"] not in existing_ids]
    if missing_rooms:
        await db.workspace_rooms.insert_many(missing_rooms)


# -------------------------
# Routes
# -------------------------

@api_router.get("/")
async def root():
    return {"message": "TeamSync Live API"}


# Simple health check for Render
@app.get("/health")
async def health_check():
    return {"status": "ok"}


# ----------- Auth Routes -----------

@api_router.post("/auth/signup", response_model=TokenResponse)
async def signup(request: SignupRequest):
    existing = await db.auth_users.find_one({"email": request.email})
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")

    auth_user = AuthUser(
        name=request.name,
        email=request.email,
        hashed_password=get_password_hash(request.password),
    )
    await db.auth_users.insert_one(auth_user.model_dump())

    access_token = create_access_token(data={"sub": auth_user.id})

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": {"id": auth_user.id, "name": auth_user.name, "email": auth_user.email},
    }


@api_router.post("/auth/login", response_model=TokenResponse)
async def login(request: LoginRequest):
    user = await db.auth_users.find_one({"email": request.email}, {"_id": 0})
    if not user or not verify_password(request.password, user["hashed_password"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    access_token = create_access_token(data={"sub": user["id"]})

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": {"id": user["id"], "name": user["name"], "email": user["email"]},
    }


@api_router.get("/auth/me")
async def get_me(current_user: dict = Depends(get_current_user)):
    return {
        "id": current_user["id"],
        "name": current_user["name"],
        "email": current_user["email"],
    }


# ----------- Room Routes -----------

@api_router.post("/rooms/create")
async def create_room(
    request: CreateRoomRequest, current_user: dict = Depends(get_current_user)
):
    room_id = str(uuid.uuid4())[:8].upper()
    while await db.rooms.find_one({"id": room_id}):
        room_id = str(uuid.uuid4())[:8].upper()

    room = Room(
        id=room_id,
        name=request.name,
        hashed_password=get_password_hash(request.password),
        creator_id=current_user["id"],
        creator_name=current_user["name"],
    )
    await db.rooms.insert_one(room.model_dump())

    return {"success": True, "room_id": room_id, "room_name": request.name}


@api_router.post("/rooms/join")
async def join_room(
    request: JoinRoomRequest, current_user: dict = Depends(get_current_user)
):
    room = await db.rooms.find_one({"id": request.room_id.upper()}, {"_id": 0})
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")

    if not verify_password(request.password, room["hashed_password"]):
        raise HTTPException(status_code=401, detail="Invalid password")

    existing_user = await db.users.find_one(
        {
            "auth_user_id": current_user["id"],
            "room_id": room["id"],
            "status": {"$ne": "offline"},
        }
    )

    if existing_user:
        await db.users.update_one(
            {"id": existing_user["id"]},
            {
                "$set": {
                    "status": "online",
                    "joined_at": datetime.now(timezone.utc).isoformat(),
                }
            },
        )
        user = User(**existing_user)
        user.status = "online"
    else:
        user = User(
            auth_user_id=current_user["id"],
            room_id=room["id"],
            name=current_user["name"],
            email=current_user["email"],
        )
        await db.users.insert_one(user.model_dump())

    activity = Activity(
        room_id=room["id"],
        user_id=user.id,
        user_name=user.name,
        action="joined",
        workspace_room=user.workspace_room,
    )
    await db.activities.insert_one(activity.model_dump())

    member_count = await db.users.count_documents(
        {"room_id": room["id"], "status": {"$ne": "offline"}}
    )
    await db.rooms.update_one(
        {"id": room["id"]}, {"$set": {"active_members": member_count}}
    )

    return {
        "success": True,
        "room": {
            "id": room["id"],
            "name": room["name"],
            "creator_name": room["creator_name"],
        },
        "user_session": user.model_dump(),
    }


@api_router.get("/rooms/current")
async def get_current_room(current_user: dict = Depends(get_current_user)):
    user_session = await db.users.find_one(
        {"auth_user_id": current_user["id"], "status": {"$ne": "offline"}}, {"_id": 0}
    )

    if not user_session:
        return {"in_room": False}

    room = await db.rooms.find_one({"id": user_session["room_id"]}, {"_id": 0})

    return {
        "in_room": True,
        "room": {
            "id": room["id"],
            "name": room["name"],
            "creator_name": room["creator_name"],
        },
        "user_session": user_session,
    }


@api_router.post("/rooms/leave")
async def leave_room(current_user: dict = Depends(get_current_user)):
    user_session = await db.users.find_one(
        {"auth_user_id": current_user["id"], "status": {"$ne": "offline"}}, {"_id": 0}
    )

    if not user_session:
        raise HTTPException(status_code=400, detail="Not in any room")

    await db.users.update_one(
        {"id": user_session["id"]}, {"$set": {"status": "offline"}}
    )

    activity = Activity(
        room_id=user_session["room_id"],
        user_id=user_session["id"],
        user_name=user_session["name"],
        action="left",
        workspace_room=user_session.get("workspace_room", "lobby"),
    )
    await db.activities.insert_one(activity.model_dump())

    member_count = await db.users.count_documents(
        {"room_id": user_session["room_id"], "status": {"$ne": "offline"}}
    )
    await db.rooms.update_one(
        {"id": user_session["room_id"]}, {"$set": {"active_members": member_count}}
    )

    return {"success": True}


# ----------- User Routes -----------

@api_router.get("/users")
async def get_users(current_user: dict = Depends(get_current_user)):
    user_session = await db.users.find_one(
        {"auth_user_id": current_user["id"], "status": {"$ne": "offline"}}
    )

    if not user_session:
        return []

    users = await db.users.find(
        {"room_id": user_session["room_id"], "status": {"$ne": "offline"}}, {"_id": 0}
    ).to_list(1000)
    return users


# ----------- Task Routes -----------

@api_router.post("/tasks/start")
async def start_task(
    task_data: TaskStart, current_user: dict = Depends(get_current_user)
):
    user_session = await db.users.find_one(
        {"auth_user_id": current_user["id"], "status": {"$ne": "offline"}}, {"_id": 0}
    )

    if not user_session:
        raise HTTPException(status_code=400, detail="Not in any room")

    start_time = datetime.now(timezone.utc).isoformat()

    await db.users.update_one(
        {"id": user_session["id"]},
        {
            "$set": {
                "current_task": task_data.task_name,
                "task_start_time": start_time,
                "progress": 0,
                "status": "online",
            }
        },
    )

    task = Task(
        room_id=user_session["room_id"],
        user_id=user_session["id"],
        user_name=user_session["name"],
        task_name=task_data.task_name,
        start_time=start_time,
        workspace_room=user_session.get("workspace_room", "lobby"),
    )
    await db.tasks.insert_one(task.model_dump())

    activity = Activity(
        room_id=user_session["room_id"],
        user_id=user_session["id"],
        user_name=user_session["name"],
        action="started",
        task_name=task_data.task_name,
        workspace_room=user_session.get("workspace_room", "lobby"),
    )
    await db.activities.insert_one(activity.model_dump())

    return {"success": True, "task_id": task.id}


@api_router.post("/tasks/end")
async def end_task(current_user: dict = Depends(get_current_user)):
    user_session = await db.users.find_one(
        {"auth_user_id": current_user["id"], "status": {"$ne": "offline"}}, {"_id": 0}
    )

    if not user_session:
        raise HTTPException(status_code=400, detail="Not in any room")

    if not user_session.get("current_task"):
        raise HTTPException(status_code=400, detail="No active task")

    end_time = datetime.now(timezone.utc).isoformat()
    start_time = user_session.get("task_start_time")

    duration = 0
    if start_time:
        # Handle "Z" timezone in ISO string
        start_dt = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(end_time.replace("Z", "+00:00"))
        duration = int((end_dt - start_dt).total_seconds())

    await db.tasks.update_one(
        {"user_id": user_session["id"], "end_time": None},
        {"$set": {"end_time": end_time, "duration": duration, "progress": 100}},
    )

    task_name = user_session["current_task"]
    await db.users.update_one(
        {"id": user_session["id"]},
        {"$set": {"current_task": None, "task_start_time": None, "progress": 0}},
    )

    activity = Activity(
        room_id=user_session["room_id"],
        user_id=user_session["id"],
        user_name=user_session["name"],
        action="completed",
        task_name=task_name,
        progress=100,
        workspace_room=user_session.get("workspace_room", "lobby"),
    )
    await db.activities.insert_one(activity.model_dump())

    return {"success": True, "duration": duration}


@api_router.post("/tasks/progress")
async def update_progress(
    task_data: TaskProgress, current_user: dict = Depends(get_current_user)
):
    user_session = await db.users.find_one(
        {"auth_user_id": current_user["id"], "status": {"$ne": "offline"}}, {"_id": 0}
    )

    if not user_session:
        raise HTTPException(status_code=400, detail="Not in any room")

    if not user_session.get("current_task"):
        raise HTTPException(status_code=400, detail="No active task")

    await db.users.update_one(
        {"id": user_session["id"]}, {"$set": {"progress": task_data.progress}}
    )

    await db.tasks.update_one(
        {"user_id": user_session["id"], "end_time": None},
        {"$set": {"progress": task_data.progress}},
    )

    activity = Activity(
        room_id=user_session["room_id"],
        user_id=user_session["id"],
        user_name=user_session["name"],
        action="updated",
        task_name=user_session["current_task"],
        progress=task_data.progress,
        workspace_room=user_session.get("workspace_room", "lobby"),
    )
    await db.activities.insert_one(activity.model_dump())

    return {"success": True}


# ----------- Activity Routes -----------

@api_router.get("/activities")
async def get_activities(
    limit: int = 50, current_user: dict = Depends(get_current_user)
):
    user_session = await db.users.find_one(
        {"auth_user_id": current_user["id"], "status": {"$ne": "offline"}}
    )

    if not user_session:
        return []

    activities = (
        await db.activities.find({"room_id": user_session["room_id"]}, {"_id": 0})
        .sort("timestamp", -1)
        .limit(limit)
        .to_list(limit)
    )
    return activities


# ----------- Workspace Rooms Routes -----------

@api_router.get("/workspace-rooms")
async def get_workspace_rooms(current_user: dict = Depends(get_current_user)):
    rooms = await db.workspace_rooms.find({}, {"_id": 0}).to_list(100)
    return rooms


@api_router.post("/workspace-rooms/join")
async def join_workspace_room(
    room_data: WorkspaceRoomJoin, current_user: dict = Depends(get_current_user)
):
    user_session = await db.users.find_one(
        {"auth_user_id": current_user["id"], "status": {"$ne": "offline"}}, {"_id": 0}
    )

    if not user_session:
        raise HTTPException(status_code=400, detail="Not in any room")

    workspace_room = await db.workspace_rooms.find_one(
        {"id": room_data.workspace_room_id}, {"_id": 0}
    )
    if not workspace_room:
        raise HTTPException(status_code=404, detail="Workspace room not found")

    await db.users.update_one(
        {"id": user_session["id"]},
        {"$set": {"workspace_room": room_data.workspace_room_id}},
    )

    return {"success": True}


# ----------- Stats Routes -----------

@api_router.get("/stats")
async def get_stats(current_user: dict = Depends(get_current_user)):
    user_session = await db.users.find_one(
        {"auth_user_id": current_user["id"], "status": {"$ne": "offline"}}
    )

    if not user_session:
        return {
            "total_users": 0,
            "active_tasks": 0,
            "total_activities": 0,
            "completed_tasks": 0,
        }

    room_id = user_session["room_id"]
    total_users = await db.users.count_documents(
        {"room_id": room_id, "status": {"$ne": "offline"}}
    )
    active_tasks = await db.users.count_documents(
        {"room_id": room_id, "current_task": {"$ne": None}}
    )
    total_activities = await db.activities.count_documents({"room_id": room_id})
    completed_tasks = await db.tasks.count_documents(
        {"room_id": room_id, "end_time": {"$ne": None}}
    )

    return {
        "total_users": total_users,
        "active_tasks": active_tasks,
        "total_activities": total_activities,
        "completed_tasks": completed_tasks,
    }


# -------------------------
# App wiring
# -------------------------

app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


@app.on_event("startup")
async def startup_event():
    await init_workspace_rooms()
    # Indexes for performance
    await db.users.create_index("auth_user_id")
    await db.users.create_index("room_id")
    await db.tasks.create_index("user_id")
    await db.activities.create_index("room_id")
    logger.info("TeamSync Live API started")


@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
