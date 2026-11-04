"""Only the explicit built shell and JS/CSS assets are publicly readable."""

import re

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from vka_api.local_http import problem

router = APIRouter(include_in_schema=False)
_ASSET = re.compile(r"assets/[A-Za-z0-9_-]+\.(js|css)")


def _file(root, asset):
    root = root.resolve(strict=True)
    path = (root / asset).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise OSError("missing build")
    return path


async def serve(request: Request, asset: str):
    if asset in ("", "index.html"):
        asset = "index.html"
    elif _ASSET.fullmatch(asset) is None:
        return problem(404, "not_found")
    try:
        path = await run_in_threadpool(_file, request.app.state.settings.web_dist, asset)
    except (OSError, ValueError, RuntimeError):
        return problem(503, "workspace_build_unavailable")
    return FileResponse(path)


async def serve_root(request: Request):
    return await serve(request, "")


router.add_api_route("/app", serve_root, methods=["GET", "HEAD"])
router.add_api_route("/app/{asset:path}", serve, methods=["GET", "HEAD"])
