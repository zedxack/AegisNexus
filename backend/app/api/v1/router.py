from fastapi import APIRouter

from app.api.v1 import (
    agent_commands,
    assistant,
    auth,
    control,
    dashboard,
    health,
    ingest,
    knowledge,
    stream,
    telegram_link,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(ingest.router)
api_router.include_router(agent_commands.router)
api_router.include_router(auth.router)
api_router.include_router(dashboard.router)
api_router.include_router(control.router)
api_router.include_router(stream.router)
api_router.include_router(assistant.router)
api_router.include_router(knowledge.router)
api_router.include_router(telegram_link.router)
