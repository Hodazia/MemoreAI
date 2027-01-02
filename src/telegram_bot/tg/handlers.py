import logging

from telegram import Message, Update
from telegram.ext import ContextTypes, ConversationHandler

from telegram_bot.agents.agent import ask_agent
from telegram_bot.core.database import AsyncSessionLocal
from telegram_bot.services.agent_runtime_client import (
    invoke_remote_agent,
    is_remote_agent_configured,
)
from telegram_bot.services.auth_service import (
    authenticate_user,
    create_telegram_session,
    get_telegram_session,
    logout_telegram_user,
    register_user,
)
from telegram_bot.services.conversation_service import (
    get_conversation_messages,
    get_or_create_conversation,
    save_message,
)

# Re-exported for backwards compatibility (bot.py imports from document_handlers).
from telegram_bot.tg.document_handlers import (  # noqa: F401
    delete_document_handler,
    document_upload_handler,
    documents_handler,
)

logger = logging.getLogger(__name__)

REGISTER_USERNAME = 1
REGISTER_PASSWORD = 2

LOGIN_USERNAME = 3
LOGIN_PASSWORD = 4

TELEGRAM_MAX_MESSAGE = 4000

# sending a long text back to the user
async def send_long_text(
    message: Message,
    text: str,
    *,
    max_length: int = TELEGRAM_MAX_MESSAGE,
    **kwargs,
) -> None:
    """Send text in Telegram-safe chunks (<= 4096 UTF-8 chars per message).

    Splits preferentially on blank lines, then newlines, then spaces.
    """
    text = text or ""
    if not text:
        await message.reply_text("(empty response)", **kwargs)
        return

    remaining = text
    while remaining:
        if len(remaining) <= max_length:
            chunk, remaining = remaining, ""
        else:
            window = remaining[:max_length]
            split_at = max(
                window.rfind("\n\n"),
                window.rfind("\n"),
                window.rfind(" "),
            )
            if split_at < max_length // 2:
                split_at = max_length
            chunk = remaining[:split_at].rstrip()
            remaining = remaining[split_at:].lstrip("\n")

        if chunk:
            await message.reply_text(chunk, **kwargs)


async def get_logged_in_user(
    telegram_user_id: int,
) -> int | None:
    async with AsyncSessionLocal() as db:
        session = await get_telegram_session(
            db,
            telegram_user_id,
        )
        return session.user_id if session else None


async def start_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if context.user_data is not None:
        context.user_data.clear()
    if update.effective_message is None or update.effective_user is None:
        return ConversationHandler.END

    telegram_user_id = update.effective_user.id
    user_id = await get_logged_in_user(telegram_user_id)

    if user_id:
        await update.effective_message.reply_text(
            "👋 Welcome back!\n\n"
            "You are currently logged in.\n\n"
            "Ask me anything and I'll help you.\n\n"
            "Commands:\n"
            "/help - Show commands\n"
            "/documents - Your uploaded documents\n"
            "/memory - Saved memories\n"
            "/logout - Logout"
        )
        return ConversationHandler.END

    await update.effective_message.reply_text(
        "👋 Welcome to the AI Agent!\n\n"
        "I can:\n"
        "🤖 Answer your questions\n"
        "💬 Maintain your conversation history\n"
        "📚 Search your uploaded documents\n"
        "🧠 Remember facts you ask me to save\n\n"
        "To get started:\n\n"
        "/register - Create an account\n"
        "/login - Login to your account\n"
        "/help - Show available commands"
    )
    return ConversationHandler.END


async def help_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if update.effective_message is None:
        return

    text = (
        "🤖 AI Agent Commands\n\n"
        "/start — Welcome & status\n"
        "/register — Create a new account\n"
        "/login — Login to your account\n"
        "/logout — Logout from your account\n"
        "/cancel — Cancel registration/login\n\n"
        "🔌 Integrations\n"
        "/connect gmail — Connect Gmail\n"
        "/connect calendar — Connect Google Calendar\n"
        "/connect notion — Connect Notion\n"
        "/connections — See connected accounts\n"
        "/disconnect gmail — Disconnect Gmail\n"
        "/disconnect calendar — Disconnect Calendar\n"
        "/disconnect notion — Disconnect Notion\n\n"
        "📚 Documents\n"
        "Send a PDF, DOCX, TXT, CSV, or MD file to upload & index it.\n"
        "/documents — List your documents\n"
        "/delete_doc <id> — Delete a document\n\n"
        "🧠 Memory\n"
        "/remember <text> — Save a memory\n"
        "/memory — View saved memories\n"
        "/memory_edit <id> <text> — Edit a memory\n"
        "/forget <id|all> — Delete memories\n\n"
        "📊 Observability\n"
        "/ai_help — AI health, cost & trace commands\n\n"
        "After logging in, just chat naturally. I’ll pick the right tool "
        "(Gmail/Calendar/Notion/doc search/web) for your request."
    )
    await send_long_text(update.effective_message, text)


async def cancel_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    if context.user_data is not None:
        context.user_data.clear()
    if update.effective_message is not None:
        await update.effective_message.reply_text(
            "Cancelled. Use /start, /login, or /register when ready."
        )
    return ConversationHandler.END


async def register_start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    context.user_data.pop("register_username", None) # delete the previous username if it is in context
    await update.effective_message.reply_text(
        "Let's create your account.\n\n"
        "Please enter a username (3–50 characters), or /cancel to stop:"
    )
    return REGISTER_USERNAME


async def register_username(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    raw = update.message.text or ""
    username = raw.strip()

    if not (3 <= len(username) <= 50):
        await update.message.reply_text(
            "Username must be between 3 and 50 characters.\n"
            "Please enter another username:"
        )
        return REGISTER_USERNAME

    context.user_data["register_username"] = username

    await update.message.reply_text(
        "Great.\n\nNow enter your password (8–128 characters):"
    )
    return REGISTER_PASSWORD


async def register_password(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    password = update.message.text or ""
    username = context.user_data.get("register_username")

    if not username:
        context.user_data.clear()
        await update.message.reply_text(
            "Your registration session expired. Please use /register again."
        )
        return ConversationHandler.END

    if not (8 <= len(password) <= 128):
        # Never persist the password in context.user_data.
        await update.message.reply_text(
            "Password must be between 8 and 128 characters.\n"
            "Please enter a different password:"
        )
        return REGISTER_PASSWORD

    async with AsyncSessionLocal() as db:
        try:
            await register_user(db, username, password)
        except ValueError as exc:
            context.user_data.pop("register_username", None)
            detail = str(exc)
            if "already exists" in detail.lower():
                await update.message.reply_text(
                    "That username already exists.\n\n"
                    "Please enter a different username:"
                )
            else:
                await update.message.reply_text(
                    f"{detail}\nPlease enter a username:"
                )
            return REGISTER_USERNAME
        except Exception:
            logger.exception("Registration failed for username=%r", username)
            context.user_data.clear()
            await update.message.reply_text(
                "Something went wrong creating your account. "
                "Please try /register again later."
            )
            return ConversationHandler.END

    context.user_data.clear()

    await update.message.reply_text(
        "✅ Registration successful!\n\n"
        "Your account has been created.\n"
        "Now use /login to authenticate."
    )
    return ConversationHandler.END


async def login_start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    context.user_data.pop("login_username", None)
    await update.effective_message.reply_text(
        "Please enter your username (or /cancel to stop):"
    )
    return LOGIN_USERNAME


async def login_username(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    context.user_data["login_username"] = (update.message.text or "").strip()

    await update.message.reply_text("Now enter your password:")
    return LOGIN_PASSWORD


async def login_password(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    username = context.user_data.get("login_username")
    password = update.message.text or ""
    telegram_user_id = update.effective_user.id

    if not username:
        context.user_data.clear()
        await update.message.reply_text(
            "Your login session expired. Please use /login again."
        )
        return ConversationHandler.END

    try:
        async with AsyncSessionLocal() as db:
            user = await authenticate_user(db, username, password)
            if user:
                await create_telegram_session(
                    db,
                    telegram_user_id,
                    user.id,
                )
    except Exception:
        logger.exception("Login failed for telegram_user_id=%s", telegram_user_id)
        context.user_data.clear()
        await update.message.reply_text(
            "Login is temporarily unavailable. Please try again shortly."
        )
        return ConversationHandler.END

    context.user_data.clear()

    if not user:
        await update.message.reply_text(
            "❌ Invalid username or password.\n\n"
            "Please try /login again."
        )
        return ConversationHandler.END

    await update.message.reply_text(
        f"✅ Welcome back, {user.username}!\n\n"
        "You are now logged in.\n\n"
        "Your conversations will now be associated with your account."
    )
    return ConversationHandler.END


async def logout_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    telegram_user_id = update.effective_user.id

    async with AsyncSessionLocal() as db:
        await logout_telegram_user(db, telegram_user_id)

    if context.user_data is not None:
        context.user_data.clear()

    await update.effective_message.reply_text("You have been logged out.")


async def message_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    message = update.effective_message
    telegram_user = update.effective_user

    if message is None or telegram_user is None:
        return

    user_text = message.text
    if not user_text or not user_text.strip():
        await message.reply_text("Please send a text message.")
        return

    telegram_user_id = telegram_user.id

    async with AsyncSessionLocal() as db:
        session = await get_telegram_session(db, telegram_user_id)
        if not session:
            await message.reply_text(
                "You are not logged in. Please use /login first."
            )
            return

        user_id = session.user_id

        conversation = await get_or_create_conversation(db, user_id=user_id)

        history = await get_conversation_messages(
            db,
            conversation.id,
            limit=20,
        )

        langchain_messages = [
            (item.role, item.content)
            for item in history
            if item.role in ("user", "assistant")
        ]
        langchain_messages.append(("user", user_text))

        await save_message(
            db,
            conversation.id,
            role="user",
            content=user_text,
        )
        conversation_id = conversation.id

    try:
        if message.chat is not None:
            await message.chat.send_action("typing")
    except Exception:
        # Typing indicator is best-effort only.
        pass

    try:
        if is_remote_agent_configured():
            response = await invoke_remote_agent(
                messages=langchain_messages,
                user_id=user_id,
                conversation_id=conversation_id,
                chat_id=message.chat.id if message.chat else None,
            )
        else:
            response = await ask_agent(
                messages=langchain_messages,
                user_id=user_id,
                conversation_id=conversation_id,
                bot=context.bot,
                chat_id=message.chat.id if message.chat else None,
            )
    except Exception:
        logger.exception("Agent invocation failed for user_id=%s", user_id)
        await message.reply_text(
            "Sorry, I couldn't process your message. Please try again."
        )
        return

    async with AsyncSessionLocal() as db:
        conversation = await get_or_create_conversation(db, user_id=user_id)
        await save_message(
            db,
            conversation.id,
            role="assistant",
            content=response,
        )

    await send_long_text(message, response)
