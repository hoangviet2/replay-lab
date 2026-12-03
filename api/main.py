from fastapi import APIRouter, FastAPI

app = FastAPI(title="Replay Lab API")

# Every route lives under /api: Caddy proxies /api to this service.
router = APIRouter(prefix="/api")


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(router)
