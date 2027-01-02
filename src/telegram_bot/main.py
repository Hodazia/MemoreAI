import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request

from telegram import Update

from telegram_bot.core.admin import create_admin_if_not_exists
from telegram_bot.core.config import get_settings
from telegram_bot.core.database import create_tables
from telegram_bot.tg.bot import create_telegram_application
from telegram_bot.api.v1.auth import router as auth_router
from telegram_bot.api.admin.extended import router as admin_router
from telegram_bot.api.v1.admin import router as admin_basic_router
from telegram_bot.api.v1.documents import router as documents_router
from telegram_bot.api.v1.knowledge import router as knowledge_router
from telegram_bot.api.v1.conversations import router as conversations_router
from telegram_bot.api.v1.integrations import router as integrations_router
from telegram_bot.api.v1.observability import router as observability_router
from telegram_bot.integrations.oauth.router import router as oauth_router
from telegram_bot.api.internal.agent import router as internal_agent_router
import telegram_bot.models  # noqa: F401 - ensure all ORM models are registered


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
# Avoid logging every outbound LLM/Telegram HTTP request at INFO.
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

settings = get_settings()

telegram_application = create_telegram_application()


def _webhook_url() -> str:
    base = settings.webhook_base_url.rstrip("/")
    path = settings.webhook_path
    if not path.startswith("/"):
        path = "/" + path
    return f"{base}{path}"


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting application...")
    use_webhook = bool(settings.webhook_base_url and settings.webhook_base_url.strip())

    tg_initialized = False
    tg_started = False
    polling_started = False

    try:
        # Create/upgrade database tables before anything queries them.
        await create_tables()

        await telegram_application.initialize()
        tg_initialized = True

        if use_webhook:
            webhook_url = _webhook_url()
            if not settings.telegram_webhook_secret:
                logger.warning(
                    "TELEGRAM_WEBHOOK_SECRET is not set. Set it so Telegram "
                    "webhook requests can be authenticated."
                )

            logger.info("Setting Telegram webhook: %s", webhook_url)
            await telegram_application.bot.set_webhook(
                url=webhook_url,
                allowed_updates=["message", "callback_query"],
                secret_token=settings.telegram_webhook_secret or None,
                drop_pending_updates=False,
            )
        else:
            # Telegram rejects getUpdates while a webhook is still configured.
            await telegram_application.bot.delete_webhook(
                drop_pending_updates=False
            )

        await telegram_application.start()
        tg_started = True

        if not use_webhook and telegram_application.updater is not None:
            await telegram_application.updater.start_polling(
                allowed_updates=["message", "callback_query"],
                drop_pending_updates=False,
            )
            polling_started = True
            logger.info("Telegram long polling started")

        await create_admin_if_not_exists()
        logger.info("Application startup complete (mode=%s)", "webhook" if use_webhook else "polling")

        yield

    finally:
        logger.info("Stopping application...")

        if polling_started and telegram_application.updater is not None:
            try:
                if telegram_application.updater.running:
                    await telegram_application.updater.stop()
            except Exception:
                logger.exception("Failed to stop Telegram polling")

        if tg_started:
            try:
                if telegram_application.running:
                    await telegram_application.stop()
            except Exception:
                logger.exception("Failed to stop Telegram application")

        if tg_initialized:
            try:
                await telegram_application.shutdown()
            except Exception:
                logger.exception("Failed to shut down Telegram application")

        # Intentionally do NOT delete the Telegram webhook on shutdown:
        # deleting it on every --reload / restart causes message loss and
        # webhook flapping.


app = FastAPI(
    title="Telegram AI Agent",
    description="AI Agent running inside Telegram",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(auth_router)
app.include_router(admin_router)
# Mounted after admin_router: /admin/users resolves to the paginated handler
# above, while unique routes (/admin/conversations, /admin/stats) are served.
app.include_router(admin_basic_router)
app.include_router(knowledge_router)
app.include_router(conversations_router)
app.include_router(integrations_router)
app.include_router(documents_router)
app.include_router(observability_router)
app.include_router(oauth_router)
app.include_router(internal_agent_router)


@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "service": "telegram-ai-agent",
        "environment": settings.app_env,
    }


@app.post(settings.webhook_path)
async def telegram_webhook(request: Request):
    expected_secret = settings.telegram_webhook_secret
    if expected_secret:
        provided = request.headers.get(
            "X-Telegram-Bot-Api-Secret-Token",
            "",
        )
        if not secrets.compare_digest(
            provided.encode("utf-8"),
            expected_secret.encode("utf-8"),
        ):
            raise HTTPException(
                status_code=403,
                detail="Invalid webhook secret token",
            )

    try:
        data = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Request body must be valid JSON",
        ) from exc

    if not isinstance(data, dict):
        raise HTTPException(
            status_code=400,
            detail="Update payload must be a JSON object",
        )

    try:
        update = Update.de_json(data=data, bot=telegram_application.bot)
    except Exception as exc:
        logger.warning("Rejected malformed Telegram update: %s", type(exc).__name__)
        raise HTTPException(
            status_code=400,
            detail="Malformed Telegram update",
        ) from exc

    if update is None:
        raise HTTPException(
            status_code=400,
            detail="Empty Telegram update",
        )

    await telegram_application.update_queue.put(update)
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "telegram_bot.main:app",
        host="0.0.0.0",
        port=settings.port,
        reload=False,
    )
