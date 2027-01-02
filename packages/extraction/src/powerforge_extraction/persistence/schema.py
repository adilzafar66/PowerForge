from sqlalchemy import text

EXTRACTION_DATABASE_HEAD = "65_0029_document_types"


def require_extraction_schema(session):
    versions = session.scalars(text("SELECT version_num FROM alembic_version")).all()
    if versions != [EXTRACTION_DATABASE_HEAD]:
        raise ValueError("Extraction requires the canonical Stage 2 publication database head")
