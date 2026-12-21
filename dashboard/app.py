"""FastAPI application factory for the system dashboard."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request as StarletteRequest
from starlette.responses import Response as StarletteResponse

from config.settings import Settings
from dashboard.alerts import AlertBuffer, emit_alert
from dashboard.auth import auth_router
from dashboard.routes.agent_api import router as agent_api_router
from dashboard.routes.alerts_api import router as alerts_api_router
from dashboard.routes.api import api_router
from dashboard.routes.carrier_api import router as carrier_api_router
from dashboard.routes.deploy_api import router as deploy_api_router
from dashboard.routes.fleet_api import router as fleet_api_router
from dashboard.routes.fleet_dashboard_api import router as fleet_dashboard_router
from dashboard.routes.fleet_ui import router as fleet_ui_router
from dashboard.routes.harvest_api import router as harvest_api_router
from dashboard.routes.listener_api import router as listener_api_router
from dashboard.routes.pages import pages_router
from dashboard.routes.payload_api import router as payload_api_router
from dashboard.routes.session_api import session_api_router
from dashboard.routes.settings_api import router as settings_api_router
from dashboard.routes.websocket import set_storage_references, ws_router

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent
_INSECURE_DEFAULT = "CHANGE_ME_IN_PRODUCTION"


class FleetConfigurationError(RuntimeError):
    """Fatal fleet configuration error that must not be downgraded."""


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifespan events."""
    settings = Settings()

    # Store config in app.state for access by route handlers
    # This is used by fleet_api.py for signature verification settings
    app.state.config = (
        settings.as_dict()
        if hasattr(settings, "as_dict")
        else (settings._config if hasattr(settings, "_config") else {})
    )
    app.state.alert_buffer = AlertBuffer()
    app.state.event_loop = asyncio.get_running_loop()
    app.state._listener_was_running = False

    # Initialize SQLiteStorage for captures (used by WebSocket handlers)
    sqlite_storage = None
    try:
        from storage.sqlite_storage import SQLiteStorage

        sqlite_path = settings.get("storage.sqlite_path", "./data/captures.db")
        sqlite_storage = SQLiteStorage(sqlite_path)
        app.state.sqlite_storage = sqlite_storage
        logger.info("SQLite storage initialized: %s", sqlite_path)
    except Exception as e:
        logger.warning("Failed to initialize SQLite storage: %s", e)

    # Listener manager (controls the E2E ingest server subprocess)
    listener_manager = None
    try:
        from server.manager import ListenerManager

        listener_manager = ListenerManager(
            app.state.config,
            data_dir=str(settings.get("general.data_dir", "data")),
        )
        app.state.listener_manager = listener_manager
        logger.info("Listener manager initialized")
    except Exception as e:
        logger.warning("Failed to initialize listener manager: %s", e)
        app.state.listener_manager = None

    listener_monitor_task = None
    if listener_manager is not None:

        async def _monitor_listener() -> None:
            while True:
                await asyncio.sleep(10)
                try:
                    st = await asyncio.to_thread(listener_manager.status)
                except Exception:
                    continue
                running = bool(st.get("running"))
                was_running = bool(getattr(app.state, "_listener_was_running", False))
                if was_running and not running:
                    emit_alert(
                        app.state,
                        "listener_stopped",
                        "Listener stopped or health check failed",
                        level="warning",
                    )
                app.state._listener_was_running = running

        listener_monitor_task = asyncio.create_task(_monitor_listener())

    # Initialize SessionStore and SessionRecorder for session recordings
    session_store = None
    session_recorder = None
    try:
        from recording.session_recorder import SessionRecorder
        from recording.session_store import SessionStore

        session_db = settings.get("recording.database_path", "./data/sessions.db")
        session_store = SessionStore(session_db)
        app.state.session_store = session_store
        frames_dir = settings.get("recording.frames_dir", "./data/sessions/frames")
        app.state.frames_dir = Path(frames_dir).resolve()
        logger.info("Session store initialized: %s", session_db)

        # Initialize SessionRecorder (used by /api/sessions/start, /stop, /recorder/status)
        # Pass None for screenshot_capture — SessionRecorder falls back to PIL.ImageGrab
        recording_config = {"recording": settings.get("recording", {})}
        session_recorder = SessionRecorder(
            config=recording_config,
            store=session_store,
            screenshot_capture=None,  # Dashboard doesn't have access to capture modules
        )
        app.state.session_recorder = session_recorder
        logger.info("Session recorder initialized (enabled=%s)", session_recorder._enabled)
    except Exception as e:
        logger.warning("Failed to initialize session store/recorder: %s", e)

    # Initialize fleet controller if enabled
    fleet_storage = None  # Track for cleanup on failure
    controller = None  # Pre-initialize to avoid UnboundLocalError
    app.state.fleet_storage = None
    if settings.get("fleet.enabled"):
        try:
            from fleet.auth import FleetAuth
            from fleet.controller import FleetController
            from storage.fleet_storage import FleetStorage

            db_path = settings.get("fleet.database_path", "./data/fleet.db")
            fleet_storage = FleetStorage(db_path)

            # Auth config
            jwt_secret = settings.get("fleet.auth.jwt_secret", _INSECURE_DEFAULT)
            allow_default = bool(settings.get("fleet.auth.allow_default_secret", False))
            env = os.environ.get("APP_ENV", "development").lower()
            effective_allow_default = allow_default or env == "development"
            if jwt_secret.lower() == _INSECURE_DEFAULT.lower() and not effective_allow_default:
                if env != "development":
                    raise FleetConfigurationError(
                        "Fleet JWT secret is set to the insecure default. "
                        "Set fleet.auth.jwt_secret in config or APP_ENV=development."
                    )
                logger.warning(
                    "Fleet JWT secret is set to the insecure default — "
                    "do NOT use in production (APP_ENV=%s)",
                    env,
                )
            auth_service = FleetAuth(
                jwt_secret,
                storage=fleet_storage,
                allow_default_secret=effective_allow_default,
            )

            # Controller config - copy to avoid mutating Settings._config
            controller_config = dict(settings.get("fleet.controller", {}))
            controller_config.update(settings.get("fleet.auth", {}))

            controller = FleetController(controller_config, fleet_storage)

            def _alert_callback(spec: dict[str, Any]) -> None:
                emit_alert(app.state, **spec)

            controller.alert_callback = _alert_callback
            await controller.start()

            app.state.fleet_storage = fleet_storage
            app.state.fleet_controller = controller
            app.state.fleet_auth = auth_service

            # Set storage references for WebSocket handlers
            set_storage_references(
                storage=sqlite_storage,
                fleet_storage=fleet_storage,
                fleet_controller=controller,
                fleet_auth=auth_service,
            )

            logger.info("Fleet controller started")

        except FleetConfigurationError:
            if fleet_storage is not None:
                with contextlib.suppress(Exception):
                    fleet_storage.close()
            app.state.fleet_controller = None
            app.state.fleet_auth = None
            app.state.fleet_storage = None
            raise
        except Exception as e:
            logger.error("Failed to start fleet controller: %s", e)
            # Stop controller if it was started (background tasks may be running)
            if controller is not None:
                with contextlib.suppress(Exception):
                    await controller.stop()
            # Don't crash app if fleet fails — close FleetStorage to prevent leak
            if fleet_storage is not None:
                with contextlib.suppress(Exception):
                    fleet_storage.close()
                fleet_storage = None
            app.state.fleet_controller = None
            app.state.fleet_auth = None
            app.state.fleet_storage = None
            # Still set SQLite storage for WebSocket handlers even if fleet fails
            if sqlite_storage:
                set_storage_references(storage=sqlite_storage)
    else:
        # Fleet disabled, but still set SQLite storage for WebSocket handlers
        if sqlite_storage:
            set_storage_references(storage=sqlite_storage)

    # Always provide FleetStorage for payload manifests / enrollment keys
    if getattr(app.state, "fleet_storage", None) is None:
        try:
            from storage.fleet_storage import FleetStorage

            fallback_storage = FleetStorage(settings.get("fleet.database_path", "./data/fleet.db"))
            app.state.fleet_storage = fallback_storage
            fleet_storage = fallback_storage
            logger.info("Fleet storage initialized (fleet controller disabled)")
        except Exception as e:
            logger.warning("Failed to initialize fleet storage: %s", e)

    if getattr(app.state, "fleet_storage", None) is not None:
        try:
            seed_keys = settings.get("fleet.enrollment.keys", []) or []
            if seed_keys:
                app.state.fleet_storage.seed_enrollment_keys(seed_keys)
        except Exception as e:
            logger.debug("Failed to seed enrollment keys: %s", e)

    yield

    # Shutdown
    if listener_monitor_task is not None:
        listener_monitor_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await listener_monitor_task
    if hasattr(app.state, "listener_manager") and app.state.listener_manager:
        try:
            await asyncio.to_thread(app.state.listener_manager.stop)
        except Exception as e:
            logger.warning("Error stopping listener manager: %s", e)

    if hasattr(app.state, "fleet_controller") and app.state.fleet_controller:
        await app.state.fleet_controller.stop()
        logger.info("Fleet controller stopped")

    fleet_storage_obj = getattr(app.state, "fleet_storage", None)
    if fleet_storage_obj is not None:
        with contextlib.suppress(Exception):
            fleet_storage_obj.close()

    # Stop session recorder (ensures any active session is finalized)
    if session_recorder:
        try:
            if session_recorder.is_recording:
                session_recorder.stop_session()
                logger.info("Session recorder stopped active recording")
        except Exception as e:
            logger.warning("Error stopping session recorder: %s", e)

    # Close session store
    if session_store:
        session_store.close()
        logger.info("Session store closed")

    # Close SQLite storage
    if sqlite_storage:
        sqlite_storage.close()
        logger.info("SQLite storage closed")


def create_app(secret_key: str = _INSECURE_DEFAULT) -> FastAPI:
    """Create and configure the FastAPI application."""
    env = os.environ.get("APP_ENV", "development").lower()

    if secret_key == _INSECURE_DEFAULT and env != "development":
        raise RuntimeError(
            "Insecure default secret_key detected in non-development mode. "
            "Set a strong secret_key in config or the APP_ENV=development "
            "environment variable to allow the default."
        )
    if secret_key == _INSECURE_DEFAULT:
        logger.warning(
            "Using insecure default secret_key — do NOT use in production (APP_ENV=%s)",
            env,
        )

    app = FastAPI(
        title="System Dashboard",
        version="1.0.0",
        docs_url="/api/docs",
        redoc_url=None,
        lifespan=lifespan,
    )

    # Security headers middleware
    class SecurityHeadersMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: StarletteRequest, call_next) -> StarletteResponse:
            response = cast(StarletteResponse, await call_next(request))
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["X-XSS-Protection"] = "1; mode=block"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            return response

    app.add_middleware(SecurityHeadersMiddleware)

    # CORS middleware — restrict origins in production
    try:
        settings = Settings()
        allowed_origins = settings.get("dashboard.allowed_origins", [])
    except Exception:
        allowed_origins = []

    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["*"],
        )
    else:
        # Development fallback: match any localhost port via regex
        app.add_middleware(
            CORSMiddleware,
            allow_origin_regex=r"^http://localhost(:\d+)?$",
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["*"],
        )

    app.add_middleware(SessionMiddleware, secret_key=secret_key)

    # CSRF protection middleware for state-changing requests
    from dashboard.auth import generate_csrf_token as _gen_csrf
    from dashboard.auth import validate_csrf_token as _validate_csrf

    class CSRFMiddleware(BaseHTTPMiddleware):
        """Validate double-submit CSRF token and seed the cookie if absent."""

        async def dispatch(self, request: StarletteRequest, call_next) -> StarletteResponse:
            csrf_cookie = request.cookies.get("csrf_token")
            if request.method in ("POST", "PUT", "DELETE"):
                path = request.url.path
                # Skip CSRF for login/logout forms, fleet agent API, WS upgrades
                if not (
                    path.startswith("/auth/login")
                    or path.startswith("/auth/logout")
                    or path.startswith("/api/v1/fleet/")
                    or path.startswith("/ws/")
                ) and not _validate_csrf(request):
                    from starlette.responses import JSONResponse

                    return JSONResponse(
                        {"detail": "CSRF token missing or invalid"},
                        status_code=403,
                    )
            response = cast(StarletteResponse, await call_next(request))
            if not csrf_cookie and "csrf_token=" not in response.headers.get("set-cookie", ""):
                response.set_cookie(
                    "csrf_token",
                    _gen_csrf(),
                    httponly=False,
                    samesite="strict",
                    secure=request.url.scheme == "https",
                )
            return response

    app.add_middleware(CSRFMiddleware)

    app.mount(
        "/static",
        StaticFiles(directory=str(BASE_DIR / "static")),
        name="static",
    )

    templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
    app.state.templates = templates

    app.include_router(auth_router)
    app.include_router(pages_router)
    app.include_router(api_router, prefix="/api")
    app.include_router(fleet_api_router, prefix="/api/v1/fleet")
    app.include_router(fleet_dashboard_router, prefix="/api/dashboard/fleet")
    app.include_router(listener_api_router, prefix="/api/dashboard")
    app.include_router(payload_api_router, prefix="/api/dashboard")
    app.include_router(harvest_api_router, prefix="/api/dashboard")
    app.include_router(alerts_api_router, prefix="/api/dashboard")
    app.include_router(agent_api_router, prefix="/api/dashboard")
    app.include_router(settings_api_router, prefix="/api/dashboard")
    app.include_router(carrier_api_router, prefix="/api/dashboard")
    app.include_router(deploy_api_router, prefix="/api/dashboard")
    app.include_router(fleet_ui_router)
    app.include_router(session_api_router)
    app.include_router(ws_router)

    return app
