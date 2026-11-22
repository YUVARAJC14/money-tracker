import os
import sys
import tempfile

# Environment must be set BEFORE the app modules are imported.
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["APP_PASSWORD"] = "test-password"
os.environ["SECRET_KEY"] = "test-secret"
os.environ["HTTPS_ONLY"] = "0"   # tests talk over plain http; a Secure cookie would never come back
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from sqlalchemy import select

from database import Base, SessionLocal, engine
from models import Account


@pytest.fixture()
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        for name in ["GPay/Bank", "Cash", "Supermoney"]:
            session.add(Account(name=name))
        session.commit()
        yield session


@pytest.fixture(autouse=True)
def _reset_login_throttle():
    import main
    main.FAILED_LOGINS.clear()
    yield
    main.FAILED_LOGINS.clear()
