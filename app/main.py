import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from mangum import Mangum
from .service import config, preload_archive_indexes
from .warm import WARM_EVENT, warm_up


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(preload_archive_indexes)
    yield


app = FastAPI(
    title=config["metadata"]["title"],
    description=config["metadata"]["description"],
    version=config["metadata"]["version"],
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count", "X-Page", "X-Per-Page", "X-Total-Pages"],
)

# Event lists run to megabytes of repetitive JSON, and API Gateway doesn't
# compress responses. Level 5 is much faster than 9 for a similar size.
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)

# Imported for its side effect: registers all routes and mounts MCP onto
# `app`. Must come after `app` is constructed above, since routes.py
# imports `app` back from this module.
from . import routes  # noqa: E402

http_handler = Mangum(app)


def lambda_handler(event, context):
    # HTTP requests can't produce this event: API Gateway puts everything
    # a client sends into other fields.
    if event == WARM_EVENT:
        return warm_up(http_handler, context)
    return http_handler(event, context)
