
import asyncio

from pathlib import Path

from langchain_community.document_loaders import (
    PyPDFLoader,
    Docx2txtLoader,
    TextLoader,
    CSVLoader,
)


SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".txt",
    ".text",
    ".csv",
    ".md",
}


async def extract_documents(
    file_path: str,
):

    path = Path(file_path)

    extension = path.suffix.lower()

    if extension == ".pdf":

        loader = PyPDFLoader(str(path))

    elif extension == ".docx":

        loader = Docx2txtLoader(str(path))

    elif extension in {".txt", ".text", ".md"}:

        loader = TextLoader(
            str(path),
            encoding="utf-8",
        )

    elif extension == ".csv":

        loader = CSVLoader(
            str(path),
            encoding="utf-8",
        )

    else:

        raise ValueError(
            f"Unsupported document format: {extension}"
        )

    documents = await asyncio.to_thread(
        loader.load
    )

    documents = [
        doc
        for doc in documents
        if doc.page_content.strip()
    ]

    if not documents:

        raise ValueError(
            "No readable text was found."
        )

    return documents
