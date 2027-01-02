import logging
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import engine
from app.core.graph import close_checkpointer, get_interview_graph, init_checkpointer
from app.documents.router import router as document_router
from app.jobs.queue import close_arq_pool
from app.observability.logs import configure_logging, request_id
from app.observability.requests import RequestLogMiddleware
from app.redis.client import close_redis_pool, init_redis_pool
from app.routes import (
    auth_router,
    chat_router,
    interview_workflow_router,
    job_router,
    message_router,
    session_router,
    usage_router,
    user_router,
)

DEBUG = os.getenv("DEBUG", "false").lower() == "true"
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))

ALLOWED_ORIGINS = os.getenv(
    "ALLOWED_ORIGINS",
    "http://localhost:3000",
).split(",")

configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        with engine.connect() as connection:
            print("Database connection successful", connection.engine.url)

    except Exception as error:
        print("Failed to connect to database")
        print(error)
        raise

    # Initialize shared LangGraph PostgreSQL checkpointer
    try:
        await init_checkpointer()
    except Exception as error:
        print("Failed to initialize checkpointer:")
        print(error)
        print("Workflows will not be available.")

    # Initialize Redis pool for cache, rate limiting, and locks.
    # If Redis is unavailable, features degrade gracefully.
    await init_redis_pool()

    yield

    # Cleanup: close the checkpointer pool
    await close_checkpointer()
    await close_arq_pool()
    await close_redis_pool()
    print("Application shutting down")


# Create FastAPI app
app = FastAPI(
    title="InterviewForgeAI Backend",
    description="Backend API for InterviewForgeAI",
    version="0.1.0",
    lifespan=lifespan,
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

# Added last, so it is the outermost and also sees what CORS answers.
app.add_middleware(RequestLogMiddleware)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
):
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "detail": jsonable_encoder(exc.errors()),
        },
    )


@app.exception_handler(Exception)
async def global_exception_handler(
    request: Request,
    exc: Exception,
):
    logger.error("Unexpected error | path=%s", request.url.path, exc_info=exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "detail": "Internal server error",
        },
        # This answer is made outside the middleware, so it needs the id here.
        headers={"X-Request-ID": request_id.get()},
    )


app.include_router(
    auth_router,
    prefix=settings.API_V1_STR,
)

app.include_router(
    user_router,
    prefix=settings.API_V1_STR,
)

app.include_router(
    session_router,
    prefix=settings.API_V1_STR,
)

app.include_router(
    message_router,
    prefix=settings.API_V1_STR,
)

app.include_router(
    chat_router,
    prefix=settings.API_V1_STR,
)

app.include_router(
    interview_workflow_router,
    prefix=settings.API_V1_STR,
)

app.include_router(
    document_router,
    prefix=settings.API_V1_STR,
)

app.include_router(
    job_router,
    prefix=settings.API_V1_STR,
)


app.include_router(
    usage_router,
    prefix=settings.API_V1_STR,
)


@app.get("/")
def root():
    return {"message": "Hello from InterviewForgeAI backend"}


@app.get("/health")
def health_check():
    checks = {
        "service": "InterviewForgeAI Backend",
        "environment": settings.ENVIRONMENT,
    }

    # Check database connectivity
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "connected"
    except Exception:
        checks["database"] = "unavailable"

    # Check Redis connectivity
    from app.redis.client import get_redis_client

    redis_client = get_redis_client()
    checks["redis"] = "connected" if redis_client is not None else "unavailable"

    # Overall status: healthy if database is connected
    # (Redis is optional — the app degrades gracefully without it)
    checks["status"] = "healthy" if checks["database"] == "connected" else "degraded"

    status_code = 200 if checks["status"] == "healthy" else 503
    return JSONResponse(content=checks, status_code=status_code)


@app.get("/ready")
def readiness_check():
    """Can this instance take requests? /health says whether it runs at all.

    A load balancer stops sending requests while this is 503, but does not restart the app.
    """
    checks = {"database": True, "interviews": True}
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        checks["database"] = False
    try:
        get_interview_graph()
    except RuntimeError:
        checks["interviews"] = False
    ready = all(checks.values())
    return JSONResponse({"ready": ready, **checks}, status_code=200 if ready else 503)


@app.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    expected = f"Bearer {settings.METRICS_TOKEN}"
    given = request.headers.get("authorization", "")
    if not settings.METRICS_TOKEN or not secrets.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=HOST,
        port=PORT,
        reload=DEBUG,
        log_level="debug" if DEBUG else "info",
    )
