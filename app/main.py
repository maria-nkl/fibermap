from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app import config
from app.admin import setup_admin
from app.auth import NeedLogin
from app.routers import api, pages
from app.services.drafts import DraftError

app = FastAPI(title="Учёт ВОЛС", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(SessionMiddleware, secret_key=config.SECRET_KEY, max_age=config.SESSION_MAX_AGE,
                   same_site="lax", https_only=config.HTTPS_ONLY)
app.mount("/static", StaticFiles(directory=config.BASE_DIR / "app" / "static"), name="static")
app.include_router(pages.router)
app.include_router(api.router)
setup_admin(app)


@app.exception_handler(NeedLogin)
async def _need_login(request: Request, exc: NeedLogin):
    if request.url.path.startswith("/api/") or request.headers.get("hx-request"):
        return JSONResponse({"detail": "Войдите в систему"}, status_code=401, headers={"HX-Redirect": "/login"})
    return RedirectResponse(f"/login?next={request.url.path}", status_code=303)


@app.exception_handler(DraftError)
async def _draft_error(request: Request, exc: DraftError):
    return JSONResponse({"detail": str(exc), "affected": getattr(exc, "affected", None)},
                        status_code=exc.status_code)
