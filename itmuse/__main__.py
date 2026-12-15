import asyncio

import uvicorn

from .main import app


def main() -> None:
    server = uvicorn.Server(uvicorn.Config(app))
    # psycopg requires a selector loop on Windows.
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(server.serve())


if __name__ == "__main__":
    main()
