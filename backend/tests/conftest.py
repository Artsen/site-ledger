import socket
from collections.abc import Generator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base


@pytest.fixture
def example_dns(monkeypatch):
    """Resolve the example.com mock HTTP origin without consulting external DNS."""
    getaddrinfo = socket.getaddrinfo

    def lookup(host, port, *args, **kwargs):
        if host == "example.com":
            # A numeric public fixture address still passes through the real IP policy.
            host = "93.184.216.34"
        return getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)


@pytest.fixture
def db_session(tmp_path) -> Generator[Session, None, None]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'test.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with SessionLocal() as session:
        yield session
