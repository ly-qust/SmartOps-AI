from alembic import context

from app.database import connect_engine, verify_instance

if context.is_offline_mode():
    raise RuntimeError("Offline SQL disabled: development instance identity required.")

engine = connect_engine(migration=True)
try:
    with engine.connect() as connection:
        verify_instance(connection)
        connection.commit()
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
