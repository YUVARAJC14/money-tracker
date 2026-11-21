from sqlalchemy import inspect

from database import Base, engine
import models  # noqa: F401

Base.metadata.create_all(engine)
print("Tables:", inspect(engine).get_table_names())