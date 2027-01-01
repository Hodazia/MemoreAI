from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from telegram_bot.api.dependencies import get_current_user
from telegram_bot.core.database import get_db
from telegram_bot.models.document import Document 
from telegram_bot.models.user import User
from telegram_bot.schemas.documents import DocumentResponse

router = APIRouter(
    prefix="/documents",
    tags=["Documents"],
)


@router.get("", response_model=list[DocumentResponse])
async def list_documents(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Document)
        .where(
            Document.user_id == current_user.id,
            Document.status != "deleted",
        )
        .order_by(Document.created_at.desc())
    )

    return result.scalars().all()


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get a single document's metadata & indexing status (owner only)."""
    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == current_user.id,
            Document.status != "deleted",
        )
    )
    document = result.scalar_one_or_none()
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )
    return document

# add new api's later, currently only lists the documents,
'''

what we should do is -
- we let a user upload the document be it in any format pdf, docx and others
and we store it in S3, store its url in documents DB url and then store the embeddings
in vector DB like pinecone
- so when a user makes a request for any of its pdf, we do RAG

But for API's we shall just let the user know different list of files that it currently has
via /documents -> list all the documents it has,

We can figure out more endpoints as well 

'''