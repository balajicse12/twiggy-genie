"""One place that connects to the database (local file, or Neon Postgres online)."""
import os
from sqlalchemy import create_engine


def make_engine():
    url = os.getenv("DATABASE_URL", "sqlite:///twiggy.db")
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(url, pool_pre_ping=True)

