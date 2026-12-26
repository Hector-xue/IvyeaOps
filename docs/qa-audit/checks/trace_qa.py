"""Pytest plugin. Log matched route templates only, never values, headers or bodies."""

import os
from pathlib import Path
import json
from starlette.routing import Route, WebSocketRoute

out = Path(os.environ["QA_TRACE"])


def instrument(cls):
    original = cls.handle

    async def handle(self, scope, receive, send):
        status = []

        async def record(message):
            if message["type"] == "http.response.start":
                status.append(message["status"])
            if message["type"] == "websocket.accept":
                status.append(101)
            await send(message)

        try:
            return await original(self, scope, receive, record)
        finally:
            with out.open("a", encoding="utf8") as f:
                print(
                    json.dumps(
                        [
                            scope.get("method", "WS"),
                            self.path,
                            status[:1],
                            os.environ.get("PYTEST_CURRENT_TEST", "").rsplit(" ", 1)[0],
                        ]
                    ),
                    file=f,
                )

    cls.handle = handle


instrument(Route)
instrument(WebSocketRoute)


def pytest_runtest_logreport(report):
    if report.when == "call" or report.failed or report.skipped:
        with out.with_suffix(".cases").open("a", encoding="utf8") as f:
            print(json.dumps([report.nodeid, report.outcome, round(report.duration, 4)]), file=f)
