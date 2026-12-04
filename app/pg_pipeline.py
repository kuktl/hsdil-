"""Fewer network round trips for pg8000.

The database is far away (Supabase in Mumbai), so every round trip costs ~40 ms. Out of the
box pg8000 spends three round trips on each query with parameters (parse, describe, then
bind/execute, each waiting for the server), one more on "begin transaction", and three on
commit or rollback. A typical API request made 7-15 round trips and took 300-1200 ms.

This sends the same protocol messages, just without waiting in between:
- a query with parameters: Parse, Bind, Describe (portal), Execute, Sync in one go
- "begin transaction" is held back and sent together with the transaction's first query
  (a transaction that never runs a query is never started, so its commit/rollback is skipped)
- commit / rollback use the simple query protocol (one round trip)

The server processes the messages in the same order as before; only the waiting changes.
The compiled drivers (psycopg, asyncpg) would avoid this but are blocked on this machine's
Windows Application Control, so pg8000 (pure Python) stays.
"""

from pg8000 import core, dbapi

_BEGIN = "begin transaction"


def _execute_unnamed(self, statement, vals=(), oids=(), stream=None):
    if stream is not None:  # COPY keeps pg8000's own path
        return _original_execute_unnamed(self, statement, vals=vals, oids=oids, stream=stream)
    begin = self.__dict__.pop("_haldi_pending_begin", False)
    if begin:
        self.send_QUERY(_BEGIN)
    context = core.Context(statement)
    self.send_PARSE(core.NULL_BYTE, statement, oids)
    self.send_BIND(core.NULL_BYTE, core.make_params(self.py_types, vals))
    self._send_message(core.DESCRIBE, core.PORTAL + core.NULL_BYTE)
    core._write(self._sock, core.EXECUTE_MSG)
    core._write(self._sock, core.SYNC_MSG)
    core._flush(self._sock)
    if begin:
        self.handle_messages(core.Context(_BEGIN))
    self.handle_messages(context)
    return context


def _execute_simple(self, statement):
    if statement == _BEGIN:
        self._haldi_pending_begin = True
        return core.Context(statement)
    begin = self.__dict__.pop("_haldi_pending_begin", False)
    if begin and statement in ("commit", "rollback"):
        return core.Context(statement)  # nothing ran, so there is no transaction to end
    if begin:
        self.send_QUERY(_BEGIN)
    context = core.Context(statement)
    self.send_QUERY(statement)
    core._flush(self._sock)
    if begin:
        self.handle_messages(core.Context(_BEGIN))
    self.handle_messages(context)
    return context


def _commit(self):
    if self.__dict__.pop("_haldi_pending_begin", False):
        return
    if self._in_transaction:
        self.execute_simple("commit")


def _rollback(self):
    if self.__dict__.pop("_haldi_pending_begin", False):
        return
    if self._in_transaction:
        self.execute_simple("rollback")


_original_execute_unnamed = core.CoreConnection.execute_unnamed


def install() -> None:
    if getattr(core.CoreConnection, "_haldi_pipelined", False):
        return
    core.CoreConnection.execute_unnamed = _execute_unnamed
    core.CoreConnection.execute_simple = _execute_simple
    dbapi.Connection.commit = _commit
    dbapi.Connection.rollback = _rollback
    core.CoreConnection._haldi_pipelined = True
