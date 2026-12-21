"""init_db must survive the api and worker starting at once on an empty database."""
import os
os.environ['DATABASE_URL'] = 'sqlite://'
os.environ['APP_PASSWORD'] = ''

import tempfile
import threading
import unittest
import uuid

from sqlalchemy import create_engine, inspect, text

from app.db import Base, init_db


class SqliteInitTests(unittest.TestCase):
    def test_creates_tables_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = create_engine(f'sqlite:///{tmp}/t.db')
            try:
                init_db(engine)
                init_db(engine)
                self.assertTrue(set(Base.metadata.tables) <= set(inspect(engine).get_table_names()))
            finally:
                engine.dispose()


@unittest.skipUnless(os.environ.get('TEST_POSTGRES_URL'), 'requires disposable PostgreSQL')
class PostgresInitRaceTests(unittest.TestCase):
    WORKERS = 6
    ROUNDS = 5

    def setUp(self):
        self.root = create_engine(os.environ['TEST_POSTGRES_URL'], pool_size=self.WORKERS + 2)
        self.schemas = []

    def tearDown(self):
        with self.root.begin() as c:
            for schema in self.schemas:
                c.execute(text(f'DROP SCHEMA IF EXISTS {schema} CASCADE'))
        self.root.dispose()

    def _concurrent_init(self):
        schema = 'initrace_' + uuid.uuid4().hex
        self.schemas.append(schema)
        with self.root.begin() as c:
            c.execute(text(f'CREATE SCHEMA {schema}'))
        engine = self.root.execution_options(schema_translate_map={None: schema})
        barrier = threading.Barrier(self.WORKERS)
        errors = []

        def run():
            try:
                barrier.wait()
                init_db(engine)
            except Exception as exc:  # collected, asserted in the main thread
                errors.append(exc)

        threads = [threading.Thread(target=run) for _ in range(self.WORKERS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        return schema, errors

    def test_concurrent_init_on_empty_schema_never_fails(self):
        for _ in range(self.ROUNDS):
            schema, errors = self._concurrent_init()
            self.assertEqual(errors, [], f'init_db raced: {errors[:1]!r}')
            names = set(inspect(self.root).get_table_names(schema=schema))
            self.assertTrue(set(Base.metadata.tables) <= names)


if __name__ == '__main__':
    unittest.main()
