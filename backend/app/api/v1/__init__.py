from fastapi import APIRouter

from app.api.v1 import health, repos

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(repos.router)
