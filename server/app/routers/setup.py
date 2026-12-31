"""First-run Setup Wizard endpoints.

GET  /api/setup/status              — check whether the wizard needs to run
GET  /api/setup/install-stream      — SSE stream: install optional local CLIs
POST /api/setup/complete            — mark setup as done (write setup_done flag)

Design notes
------------
- needs_setup is True only when setup_done is explicitly False AND no password
  has been set yet (covers fresh installs).  Users who already configured the
  server manually before this feature existed will have setup_done=False but
  a password set, so they won't be forced through the wizard.
- The install-stream endpoint runs the platform installer in a subprocess and
  streams stdout/stderr as SSE events so the frontend can show a live log.
- All endpoints require authentication so an unauthenticated visitor cannot
  trigger package installations.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.core.security import require_admin, require_user
from app.services import setup_service as _svc
from app.services.setup_service import _install_stream

router = APIRouter()


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

@router.get("/setup/status")
def setup_status(_u: str = Depends(require_user)):
    """Return whether the first-run wizard needs to run and what's configured."""
    return _svc.setup_status()


@router.get("/setup/update-info")
def update_info(_u: str = Depends(require_user)):
    return _svc.update_info()


@router.post("/setup/update")
def start_windows_update(_u: str = Depends(require_user)):
    """Deprecated external update wizard."""
    return _svc.start_windows_update()


@router.post("/setup/update/download")
def update_download(target: str = "", _u: str = Depends(require_user)):
    """Start downloading the latest Windows x64 bundle in the background."""
    return _svc.update_download(target)


@router.post("/setup/update/import")
async def import_package(request: Request, _u: str = Depends(require_admin)):
    return await _svc.update_import(request.stream(), request.headers.get("content-length"),
                                    request.headers.get("x-ivyea-manifest", ""))


@router.get("/setup/update/progress")
def update_progress(_u: str = Depends(require_user)):
    return _svc.update_progress()


@router.post("/setup/update/install")
def update_install(target: str = "", _u: str = Depends(require_user)):
    """Hand a verified program slot to the Windows supervisor."""
    return _svc.update_install(target)


@router.get("/setup/install-stream")
async def install_stream(agent: str, _u: str = Depends(require_user)):
    """SSE endpoint: stream install output for the given agent（每行一帧，纯文本 data: 行）。"""
    lines = _install_stream(agent)

    async def encode():
        try:
            async for line in lines:
                yield f"data: {line}\n\n"
        finally:
            await lines.aclose()

    return StreamingResponse(
        encode(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable nginx buffering
        },
    )


# ---------------------------------------------------------------------------
# Complete setup
# ---------------------------------------------------------------------------

@router.post("/setup/complete")
def setup_complete(_u: str = Depends(require_user)):
    """Mark the first-run wizard as complete."""
    return _svc.setup_complete()
