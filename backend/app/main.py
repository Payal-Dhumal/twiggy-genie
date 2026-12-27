from __future__ import annotations

from contextlib import asynccontextmanager
import mimetypes
from pathlib import Path

mimetypes.add_type("application/wasm", ".wasm")

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.app.auth.routes import router as auth_router
from backend.app.commerce.routes import router as commerce_router
from backend.app.config import ROOT_DIR, get_settings
from backend.app.db import init_db
from backend.app.genie.routes import router as genie_router
from backend.app.mcp_server.server import build_mcp_app, create_mcp_server
from backend.app.voice.routes import router as voice_router

WEB_DIST_DIR = ROOT_DIR / "web" / "dist"


def create_app() -> FastAPI:
    mcp_server = create_mcp_server()
    mcp_app = build_mcp_app(mcp_server)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        import threading
        from backend.app.voice import tts as voice_tts

        cfg = get_settings()
        if cfg.is_production and cfg.fixed_clock_iso:
            raise RuntimeError("Refusing to start in production with FIXED_CLOCK_ISO set.")

        init_db()
        # Load/warm local TTS lazily only when VOICE_ENABLED=true
        if cfg.voice_enabled and voice_tts.mesm_tts_available():
            threading.Thread(target=voice_tts.get_mesm_tts, daemon=True).start()
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(
        title="Twiggy Genie API",
        version="1.0.0",
        lifespan=lifespan,
    )

    settings = get_settings()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.public_base_url, "http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            '<rect width="64" height="64" rx="16" fill="#0f172a"/>'
            '<text x="32" y="42" text-anchor="middle" font-family="system-ui,sans-serif" '
            'font-size="30" font-weight="700" fill="#ffffff">t<tspan fill="#ea580c">.</tspan></text>'
            "</svg>"
        )
        from fastapi.responses import Response

        return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/api/suggestions")
    def suggestions_endpoint(city: str = "Bengaluru"):
        from backend.app.suggestions.context import build_suggestions, fetch_weather_cached

        weather = fetch_weather_cached(city)
        return build_suggestions(city, weather=weather)

    # Declare API routes first
    app.include_router(auth_router)
    app.include_router(commerce_router)
    app.include_router(genie_router)
    app.include_router(voice_router)

    # Serve built React static assets when present
    assets_dir = WEB_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    # Serve TEN VAD WebAssembly assets when present
    vad_dir = WEB_DIST_DIR / "vad"
    if vad_dir.exists():
        app.mount("/vad", StaticFiles(directory=str(vad_dir)), name="vad")

    # Serve SPA root & known client-side pages (avoiding catch-all that would swallow GET /mcp)
    def _serve_index():
        index_file = WEB_DIST_DIR / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        raise HTTPException(status_code=404, detail="Web UI not built. Run npm run build in web/.")

    @app.get("/")
    def spa_root():
        return _serve_index()

    @app.get("/login")
    def spa_login():
        return _serve_index()

    @app.get("/signup")
    def spa_signup():
        return _serve_index()

    @app.get("/profile")
    def spa_profile():
        return _serve_index()

    @app.get("/chat")
    def spa_chat():
        return _serve_index()

    # Mount MCP Streamable HTTP app LAST at "/" so /mcp matches EXACTLY with no redirect to /mcp/
    app.mount("/", mcp_app)

    return app


app = create_app()
