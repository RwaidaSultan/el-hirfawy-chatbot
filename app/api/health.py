"""Health endpoints (no authentication: used by load balancers / uptime checks)."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.services.categories_service import CategoriesUnavailableError

router = APIRouter()


@router.get("/")
async def home():
    return {"message": "Welcome to El Hirfawy Chatbot API", "status": "running"}


@router.get("/health")
async def health_check():
    """Liveness: the process is up."""
    return {"status": "ok", "message": "Chatbot API is running"}


@router.get("/health/ready")
async def readiness(request: Request):
    """Readiness: can we actually serve customers? (categories reachable)."""
    container = request.app.state.container
    try:
        await container.categories.get()
    except CategoriesUnavailableError:
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "categories": container.categories.status()},
        )
    return {"status": "ready", "categories": container.categories.status()}
