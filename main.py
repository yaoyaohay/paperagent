"""PaperAgent entry point — run the v0.3 Web Demo API."""

from __future__ import annotations


def main() -> None:
    import uvicorn

    uvicorn.run(
        "app.api.app:app",
        host="127.0.0.1",
        port=8000,
        reload=False,
    )


if __name__ == "__main__":
    main()
