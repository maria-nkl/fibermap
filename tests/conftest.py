import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp(prefix="fibermap-test-")
os.environ["FIBERMAP_DATA"] = _tmp
os.environ["FIBERMAP_DATABASE_URL"] = f"sqlite:///{_tmp}/test.sqlite3"

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.db import Base, make_engine  # noqa: E402
from app.models import User  # noqa: E402
from app.seed import seed_demo, seed_refs, seed_users  # noqa: E402


@pytest.fixture()
def session(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path / 'db.sqlite3'}")
    Base.metadata.create_all(eng)
    S = sessionmaker(eng, expire_on_commit=False)
    with S() as s:
        r = seed_refs(s)
        seed_users(s)
        seed_demo(s, r)
        s.commit()
        s.refs = r
        yield s
    eng.dispose()


@pytest.fixture()
def users(session):
    return {u.login: u for u in session.scalars(select(User))}
