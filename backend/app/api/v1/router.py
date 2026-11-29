from fastapi import APIRouter

from app.api.v1 import agent_commands, health, ingest

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(ingest.router)
api_router.include_router(agent_commands.router)
