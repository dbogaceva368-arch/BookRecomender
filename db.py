# -*- coding: utf-8 -*-
"""Доступ к базе данных. Основной режим: Microsoft SQL Server через pyodbc.
Для автоматических проверок без сервера допускается SQLite (переменная BOOKS_SQLITE)."""
import os
import datetime
import decimal
import sqlite3
from flask import g
import config


class DB:
    def __init__(self):
        path = os.environ.get("BOOKS_SQLITE")
        if path:
            sqlite3.register_adapter(datetime.datetime, lambda d: d.strftime("%Y-%m-%d %H:%M:%S"))
            self.kind = "sqlite"
            self.conn = sqlite3.connect(path)
            self.conn.execute("PRAGMA foreign_keys=ON")
        else:
            import pyodbc
            self.kind = "mssql"
            self.conn = pyodbc.connect(config.MSSQL)

    @staticmethod
    def _clean(v):
        if isinstance(v, decimal.Decimal):
            return float(v)
        return v

    def q(self, sql, params=()):
        """SELECT: список словарей."""
        cur = self.conn.cursor()
        cur.execute(sql, params)
        names = [d[0] for d in cur.description]
        rows = [dict(zip(names, (self._clean(v) for v in r))) for r in cur.fetchall()]
        cur.close()
        return rows

    def one(self, sql, params=()):
        rows = self.q(sql, params)
        return rows[0] if rows else None

    def ex(self, sql, params=()):
        """INSERT/UPDATE/DELETE без возврата данных."""
        cur = self.conn.cursor()
        cur.execute(sql, params)
        n = cur.rowcount
        cur.close()
        return n

    def many(self, sql, rows):
        cur = self.conn.cursor()
        cur.executemany(sql, rows)
        cur.close()

    def insert(self, sql, params=()):
        """INSERT с возвратом Id новой записи."""
        cur = self.conn.cursor()
        if self.kind == "mssql":
            cur.execute("SET NOCOUNT ON; " + sql + "; SELECT CAST(SCOPE_IDENTITY() AS INT);", params)
            new_id = cur.fetchone()[0]
        else:
            cur.execute(sql, params)
            new_id = cur.lastrowid
        cur.close()
        return new_id

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()


def get_db():
    if "db" not in g:
        g.db = DB()
    return g.db


def close_db(exc=None):
    d = g.pop("db", None)
    if d is not None:
        try:
            if exc is not None:
                d.rollback()
        finally:
            d.close()
