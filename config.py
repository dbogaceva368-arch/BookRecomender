# -*- coding: utf-8 -*-
"""Настройки приложения.

Строка подключения берется из переменной окружения BOOKS_MSSQL
(так же, как в проекте medsklad). Если переменная не задана,
используется строка по умолчанию ниже.
"""
import os

DEFAULT_MSSQL = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=DESKTOP-NLNIFUM;"
    "DATABASE=BookRecommender;"
    "Trusted_Connection=yes;"
    "TrustServerCertificate=yes"
)
MSSQL = os.environ.get("BOOKS_MSSQL", DEFAULT_MSSQL)
SECRET_KEY = os.environ.get("BOOKS_SECRET", "dev-secret-change-me")

# Параметры рекомендательной системы
ALPHA = 0.6          # вес коллаборативной части в гибридной оценке (формула 3 отчета)
TOP_NEIGHBORS = 20   # сколько похожих книг хранить для каждой книги
K = 10               # длина списка рекомендаций
