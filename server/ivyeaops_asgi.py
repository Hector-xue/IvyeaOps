"""Reserve the service port and data directory before importing business routes."""


def _serve():
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--no-access-log", action="store_true")
    args = parser.parse_args()
    config = uvicorn.Config("ivyeaops_asgi:app", host=args.host, port=args.port,
                            access_log=not args.no_access_log)
    with config.bind_socket() as listener:
        server = uvicorn.Server(config)
        server.run(sockets=[listener])
        if not server.started:
            raise SystemExit(3)


if __name__ == "__main__":
    _serve()
else:
    from app.core import writer
    from app.core.config import settings

    writer.reserve(settings.data_dir)
    from app.main import app as app
