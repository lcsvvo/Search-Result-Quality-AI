"""Local-only backend. Run with one worker and access logging disabled."""
from contextlib import asynccontextmanager
import os
import asyncio
import re

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.integration.schemas import AnalysisResponse, InputError
from .model_manager import ModelManager, ServiceUnavailable
from .schemas import AnalyzeInput, ErrorResponse, HealthResponse, MAX_REQUEST_BYTES, ModelsResponse


class LocalRequestBoundary:
    """Reject foreign browser origins and cap streamed bodies before JSON parsing."""
    def __init__(self, app, max_bytes=MAX_REQUEST_BYTES, extension_origin=None):
        self.app, self.max_bytes = app, max_bytes
        self.extension_origin = extension_origin.encode("ascii") if extension_origin else None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.lower(): v for k, v in scope["headers"]}
        host = headers.get(b"host", b"").decode("latin1")
        origin = headers.get(b"origin")
        expected = f'{scope["scheme"]}://{host}'.encode("latin1")
        if origin is not None and origin not in (expected, self.extension_origin):
            return await JSONResponse({"detail": "origin_not_allowed"}, 403)(scope, receive, send)
        if scope["method"] == "POST" and scope["path"] == "/analyze":
            if headers.get(b"content-encoding", b"identity").lower() != b"identity":
                return await JSONResponse({"detail": "unsupported_content_encoding"}, 415)(scope, receive, send)
            content_type = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
            if content_type != b"application/json":
                return await JSONResponse({"detail": "application_json_required"}, 415)(scope, receive, send)
            try:
                length = int(headers.get(b"content-length", b"0"))
                if length < 0:
                    raise ValueError
            except ValueError:
                return await JSONResponse({"detail": "invalid_content_length"}, 400)(scope, receive, send)
            if length > self.max_bytes:
                return await JSONResponse({"detail": "request_too_large"}, 413)(scope, receive, send)
            chunks, size = [], 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                size += len(chunk)
                if size > self.max_bytes:
                    return await JSONResponse({"detail": "request_too_large"}, 413)(scope, receive, send)
                chunks.append(chunk)
                if not message.get("more_body", False):
                    break
            body = b"".join(chunks)
            async def replay():
                return {"type": "http.request", "body": body, "more_body": False}
            return await self.app(scope, replay, send)
        return await self.app(scope, receive, send)


def create_app(*, mode=None, manager=None, extension_origin=None):
    selected = mode if mode is not None else os.environ.get("SEARCH_QUALITY_MODE", "real")
    extension_origin = extension_origin or os.environ.get("SEARCH_QUALITY_EXTENSION_ORIGIN")
    if extension_origin and not re.fullmatch(r"chrome-extension://[a-p]{32}", extension_origin):
        raise ValueError("invalid_extension_origin")
    model_manager = manager if manager is not None else ModelManager(selected)

    @asynccontextmanager
    async def lifespan(app):
        # Load native ML libraries on the main thread during startup (macOS).
        model_manager.start()
        try:
            yield
        finally:
            await run_in_threadpool(model_manager.close)

    app = FastAPI(title="Search Result Quality API", version="0.1.0", lifespan=lifespan,
                  description="Local Chrome extension backend. Mock results are functional fixtures.")
    app.state.model_manager = model_manager
    if extension_origin:
        app.add_middleware(CORSMiddleware, allow_origins=[extension_origin],
                           allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
    app.add_middleware(LocalRequestBoundary, extension_origin=extension_origin)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"], www_redirect=False)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc):
        # Pydantic's default errors include input values and validator context.
        return JSONResponse({"detail": "invalid_request"}, status_code=422)

    @app.get("/health", response_model=HealthResponse)
    async def health():
        state = model_manager.snapshot()
        return HealthResponse(analysis_ready=state["analysis_ready"], mode=state["mode"])

    @app.get("/models", response_model=ModelsResponse)
    async def models():
        return model_manager.snapshot()

    @app.post("/analyze", response_model=AnalysisResponse,
              responses={code: {"model": ErrorResponse} for code in (413, 415, 422, 500, 503)})
    async def analyze(payload: AnalyzeInput):
        # FastAPI runs sync handlers in its thread pool; one inference at a time.
        try:
            result = await asyncio.wait_for(asyncio.to_thread(model_manager.analyze, payload.to_internal()),
                                            timeout=float(os.environ.get("SEARCH_QUALITY_TIMEOUT", "90")))
            # Validate serialization inside the protected boundary as well.
            return JSONResponse(result)
        except asyncio.TimeoutError:
            return JSONResponse({"detail": "analysis_timeout"}, 504)
        except InputError:
            return JSONResponse({"detail": "invalid_request"}, 422)
        except ServiceUnavailable as exc:
            detail = "analysis_busy" if str(exc) == "analysis_busy" else "analysis_not_ready"
            return JSONResponse({"detail": detail}, 503)
        except Exception:
            return JSONResponse({"detail": "analysis_failed"}, 500)

    return app


app = create_app()
