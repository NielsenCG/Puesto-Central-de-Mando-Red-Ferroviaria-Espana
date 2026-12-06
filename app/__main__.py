"""Arranque cómodo: `python -m app [--demo] [--port 8000]`."""

from __future__ import annotations

import argparse
import os

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Centro de Control Ferroviario IA")
    parser.add_argument("--demo", action="store_true", help="usar el simulador en lugar de las APIs públicas")
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    args = parser.parse_args()
    if args.demo:
        os.environ["DATA_MODE"] = "demo"
    uvicorn.run("app.main:create_app", factory=True, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
