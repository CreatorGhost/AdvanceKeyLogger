"""Page routes — serve HTML templates."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.responses import Response

from dashboard.auth import get_current_user, require_auth

pages_router = APIRouter(tags=["pages"])


@pages_router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> Response:
    """Render login page."""
    if get_current_user(request):
        return RedirectResponse(url="/dashboard", status_code=302)
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(request, "login.html", {"error": None})


@pages_router.get("/", response_class=HTMLResponse)
async def landing_page(request: Request) -> HTMLResponse:
    """Render public landing page (no auth required)."""
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(request, "landing.html", {})


@pages_router.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page(request: Request) -> Response:
    """Render main dashboard."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "user": get_current_user(request),
            "page": "dashboard",
        },
    )


@pages_router.get("/live", response_class=HTMLResponse)
async def live_dashboard_page(request: Request) -> Response:
    """Render real-time live dashboard with WebSocket support."""
    user = get_current_user(request)
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "live.html",
        {
            "user": user,
            "page": "live",
            "enable_websocket": True,
        },
    )


@pages_router.get("/captures", response_class=HTMLResponse)
async def captures_page(request: Request) -> Response:
    """Render captures viewer page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "captures.html",
        {
            "user": get_current_user(request),
            "page": "captures",
        },
    )


@pages_router.get("/screenshots", response_class=HTMLResponse)
async def screenshots_page(request: Request) -> Response:
    """Render screenshots gallery page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "screenshots.html",
        {
            "user": get_current_user(request),
            "page": "screenshots",
        },
    )


@pages_router.get("/analytics", response_class=HTMLResponse)
async def analytics_page(request: Request) -> Response:
    """Render analytics page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "analytics.html",
        {
            "user": get_current_user(request),
            "page": "analytics",
        },
    )


@pages_router.get("/sessions", response_class=HTMLResponse)
async def sessions_page(request: Request) -> Response:
    """Render session recordings list page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "sessions.html",
        {
            "user": get_current_user(request),
            "page": "sessions",
        },
    )


@pages_router.get("/sessions/{session_id}/replay", response_class=HTMLResponse)
async def session_replay_page(request: Request, session_id: str) -> Response:
    """Render session replay player page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "session_replay.html",
        {
            "user": get_current_user(request),
            "page": "sessions",
            "session_id": session_id,
        },
    )


@pages_router.get("/deploy", response_class=HTMLResponse)
async def deploy_page(request: Request) -> Response:
    """Render one-click mission deploy page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "deploy.html",
        {
            "user": get_current_user(request),
            "page": "deploy",
        },
    )


@pages_router.get("/listener", response_class=HTMLResponse)
async def listener_page(request: Request) -> Response:
    """Render listener control page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "listener.html",
        {
            "user": get_current_user(request),
            "page": "listener",
        },
    )


@pages_router.get("/payload", response_class=HTMLResponse)
async def payload_page(request: Request) -> Response:
    """Render payload builder page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "payload_builder.html",
        {
            "user": get_current_user(request),
            "page": "payload",
        },
    )


@pages_router.get("/carrier", response_class=HTMLResponse)
async def carrier_page(request: Request) -> Response:
    """Render Carrier Studio (steganographic payload delivery)."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "carrier.html",
        {
            "user": get_current_user(request),
            "page": "carrier",
        },
    )


@pages_router.get("/harvest", response_class=HTMLResponse)
async def harvest_page(request: Request) -> Response:
    """Render credential harvest page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "harvest.html",
        {
            "user": get_current_user(request),
            "page": "harvest",
        },
    )


@pages_router.get("/agents/{agent_id}", response_class=HTMLResponse)
async def agent_timeline_page(request: Request, agent_id: str) -> Response:
    """Render unified per-agent timeline page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "agent_timeline.html",
        {
            "user": get_current_user(request),
            "page": "agents",
            "agent_id": agent_id,
        },
    )


@pages_router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request) -> Response:
    """Render settings page."""
    redirect = require_auth(request)
    if redirect:
        return redirect
    templates = getattr(request.app.state, "templates", None)
    if templates is None:
        raise HTTPException(status_code=503, detail="Dashboard templates not initialized")
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "user": get_current_user(request),
            "page": "settings",
        },
    )
