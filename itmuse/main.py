import asyncio

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI

from .api import router
from .config import database_url, fns_soap_url
from .database import create_pool, ensure_schema
from .worker import Worker


# Manages the lifespan of the FastAPI app, including database, http client, and worker.
class Lifespan:
    def __init__(self, app: FastAPI) -> None:
        load_dotenv()
        url = fns_soap_url()

        self.app = app
        # Signal to stop the worker.
        self.stop = asyncio.Event()
        self.pool = create_pool(database_url())
        self.client = httpx.AsyncClient(timeout=15.0)
        self.worker = Worker(self.pool, self.client, url)

    async def __aenter__(self) -> None:
        try:
            await self.pool.open()
            await ensure_schema(self.pool)
            self.app.state.pool = self.pool
            self.task = asyncio.create_task(self.worker.run(self.stop))
        except BaseException:
            # Fastapi won't call exit if startup fails.
            await self.close_resources()
            raise

    async def __aexit__(self, *_: object) -> None:
        self.stop.set()
        try:
            await self.task
        finally:
            await self.close_resources()

    async def close_resources(self) -> None:
        try:
            await self.client.aclose()
        finally:
            await self.pool.close()


app = FastAPI(title="FNS partner adapter", lifespan=Lifespan)
app.include_router(router)
