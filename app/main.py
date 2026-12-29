from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from swagger_ui_bundle import swagger_ui_path

from app.composition.database import close_database
from app.config import settings
from app.core.errors import register_error_handlers
from app.core.logging import setup_logging
from app.core.middleware import RequestIDMiddleware, SecurityHeadersMiddleware
from app.core.redis import (
    close_arq_pool,
    close_redis,
    init_redis,
)
from app.routers.admin_group_mappings import (
    router as admin_group_mappings_router,
)
from app.routers.admin_users import (
    router as admin_users_router,
)
from app.routers.audit import router as audit_logs_router
from app.routers.health import router as health_router
from app.routers.identity import (
    admin_idp_router,
    auth_sso_router,
    org_units_router,
    roles_router,
    unit_types_router,
)
from app.routers.identity import router as identity_router
from app.routers.knowledge_base import (
    admin_ingestion_router,
    articles_router,
    categories_router,
)
from app.routers.platform_admin import router as platform_admin_router
from app.routers.security import require_authenticated_user
from app.routers.tenants import router as tenants_router

public_router = APIRouter()
public_router.include_router(health_router)
public_router.include_router(platform_admin_router, prefix=settings.API_V1_STR)
public_router.include_router(tenants_router, prefix=settings.API_V1_STR)
public_router.include_router(identity_router, prefix=settings.API_V1_STR)
public_router.include_router(unit_types_router, prefix=settings.API_V1_STR)
public_router.include_router(org_units_router, prefix=settings.API_V1_STR)
public_router.include_router(admin_idp_router, prefix=settings.API_V1_STR)
public_router.include_router(admin_group_mappings_router, prefix=settings.API_V1_STR)
public_router.include_router(admin_users_router, prefix=settings.API_V1_STR)
public_router.include_router(audit_logs_router, prefix=settings.API_V1_STR)
public_router.include_router(auth_sso_router, prefix=settings.API_V1_STR)
public_router.include_router(roles_router, prefix=settings.API_V1_STR)
public_router.include_router(admin_ingestion_router, prefix=settings.API_V1_STR)
public_router.include_router(categories_router, prefix=settings.API_V1_STR)
public_router.include_router(articles_router, prefix=settings.API_V1_STR)

secured_router = APIRouter(dependencies=[Depends(require_authenticated_user)])


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    setup_logging()
    init_redis(settings.REDIS_URL)
    try:
        yield
    finally:
        await close_arq_pool()
        await close_redis()
        await close_database()


app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    docs_url=None,
    lifespan=lifespan,
)
app.openapi_version = "3.0.3"

app.mount(
    "/static/swagger-ui",
    StaticFiles(directory=str(swagger_ui_path)),
    name="swagger-ui",
)


@app.get("/docs", include_in_schema=False)
async def custom_swagger_ui_html() -> HTMLResponse:
    return get_swagger_ui_html(
        openapi_url=app.openapi_url or f"{settings.API_V1_STR}/openapi.json",
        title=f"{app.title} - Swagger UI",
        swagger_js_url="/static/swagger-ui/swagger-ui-bundle.js",
        swagger_css_url="/static/swagger-ui/swagger-ui.css",
        swagger_favicon_url="/static/swagger-ui/favicon-32x32.png",
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Tenant-Subdomain",
        "X-Tenant",
        "X-Request-ID",
    ],
)
app.add_middleware(RequestIDMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
register_error_handlers(app)


app.include_router(public_router)
app.include_router(secured_router)

# Mount static assets for local dev fallback (in production, NGINX intercepts /assets/ directly)
try:
    Path(settings.ASSETS_STORAGE_DIR).mkdir(parents=True, exist_ok=True)
    app.mount(
        "/assets", StaticFiles(directory=settings.ASSETS_STORAGE_DIR), name="assets"
    )
except OSError:
    pass
