# -*- coding: utf-8 -*-
"""Модуль рекомендаций: гибридный метод (item-based коллаборативная фильтрация
+ контентная фильтрация), резервный режим «популярные книги», оценка качества.
Реализован средствами стандартной библиотеки Python."""
import math
import re
import random
from collections import defaultdict
import config

# Веса неявных событий (наименьший у просмотра, наибольший у покупки)
WEIGHTS = {"View": 1, "AddToCart": 3, "Purchase": 4}
POSITIVE = 3          # порог интереса, с которого книга считается «понравившейся»


# ---------------------------------------------------------------- данные
def build_interests(ratings, events):
    """ratings: [(user, book, value)], events: [(user, book, type)].
    Возвращает {user: {book: интерес}}. Явная оценка заменяет неявные веса."""
    res = defaultdict(dict)
    for u, b, t in events:
        w = WEIGHTS.get(t, 0)
        if w > res[u].get(b, 0):
            res[u][b] = w
    for u, b, v in ratings:
        res[u][b] = v
    return res


def load_interests(db, user_id=None):
    where, p = ("", ()) if user_id is None else (" WHERE UserId = ?", (user_id,))
    ratings = [(r["UserId"], r["BookId"], r["Value"]) for r in db.q("SELECT UserId, BookId, [Value] FROM Оценки" + where, p)]
    events = [(r["UserId"], r["BookId"], r["EventType"]) for r in db.q("SELECT UserId, BookId, EventType FROM СобытияПользователей" + where, p)]
    return build_interests(ratings, events)


# ---------------------------------------------------------------- сходство
def _cosine_from_dots(dots, norms):
    res = {}
    for (i, j), d in dots.items():
        den = norms[i] * norms[j]
        if den > 0:
            res[(i, j)] = d / den
    return res


def cf_similarity(interests):
    """Косинусное сходство книг по столбцам матрицы интересов."""
    dots = defaultdict(float)
    sq = defaultdict(float)
    for u, items in interests.items():
        lst = [(b, v) for b, v in items.items() if v > 0]
        for b, v in lst:
            sq[b] += v * v
        for x in range(len(lst)):
            for y in range(x + 1, len(lst)):
                (b1, v1), (b2, v2) = lst[x], lst[y]
                key = (b1, b2) if b1 < b2 else (b2, b1)
                dots[key] += v1 * v2
    norms = {b: math.sqrt(s) for b, s in sq.items()}
    half = _cosine_from_dots(dots, norms)
    full = {}
    for (i, j), s in half.items():
        full[(i, j)] = s
        full[(j, i)] = s
    return full


def _tokens(text):
    return [w[:5] for w in re.findall(r"[a-zа-я0-9]{3,}", (text or "").lower())]


def cb_similarity(books):
    """Контентное сходство: TF-IDF по названию и описанию + жанр и автор."""
    docs = {}
    df = defaultdict(int)
    for b in books:
        tf = defaultdict(float)
        for t in _tokens(b["Title"] + " " + (b.get("Description") or "")):
            tf[t] += 1
        tf["g:%s" % b["GenreId"]] += 3
        tf["a:%s" % b["AuthorId"]] += 2
        docs[b["Id"]] = tf
        for t in tf:
            df[t] += 1
    n = max(len(books), 1)
    vecs, norms = {}, {}
    for bid, tf in docs.items():
        v = {t: c * math.log(1 + n / df[t]) for t, c in tf.items()}
        vecs[bid] = v
        norms[bid] = math.sqrt(sum(x * x for x in v.values()))
    post = defaultdict(list)
    for bid, v in vecs.items():
        for t, x in v.items():
            post[t].append((bid, x))
    dots = defaultdict(float)
    for t, lst in post.items():
        for a in range(len(lst)):
            for c in range(a + 1, len(lst)):
                (b1, x1), (b2, x2) = lst[a], lst[c]
                key = (b1, b2) if b1 < b2 else (b2, b1)
                dots[key] += x1 * x2
    half = _cosine_from_dots(dots, norms)
    full = {}
    for (i, j), s in half.items():
        full[(i, j)] = s
        full[(j, i)] = s
    return full


def hybrid_similarity(interests, books, alpha=None, top=None):
    """Возвращает {book: [(other, cf, cb, score), ...]} (лучшие top соседей)."""
    alpha = config.ALPHA if alpha is None else alpha
    top = config.TOP_NEIGHBORS if top is None else top
    cf = cf_similarity(interests)
    cb = cb_similarity(books)
    pairs = set(cf) | set(cb)
    by_book = defaultdict(list)
    for (i, j) in pairs:
        c1 = cf.get((i, j), 0.0)
        c2 = cb.get((i, j), 0.0)
        s = alpha * c1 + (1 - alpha) * c2
        if s > 0:
            by_book[i].append((j, c1, c2, s))
    for i in by_book:
        by_book[i].sort(key=lambda x: -x[3])
        by_book[i] = by_book[i][:top]
    return by_book


# ---------------------------------------------------------------- рекомендации
def popular_books(interests, books, owned=(), limit=None):
    """Популярные книги из разных жанров (резервный режим для нового пользователя)."""
    limit = config.K if limit is None else limit
    cnt = defaultdict(float)
    for u, items in interests.items():
        for b, v in items.items():
            if v >= POSITIVE:
                cnt[b] += 1 + (v - POSITIVE) * 0.25
    by_genre = defaultdict(list)
    for b in books:
        if b["Id"] in owned:
            continue
        by_genre[b["GenreId"]].append(b["Id"])
    for g in by_genre:
        by_genre[g].sort(key=lambda x: -cnt.get(x, 0))
    order = sorted(by_genre, key=lambda g: -cnt.get(by_genre[g][0], 0))
    res = []
    layer = 0
    while len(res) < limit:
        added = False
        for g in order:
            if layer < len(by_genre[g]) and len(res) < limit:
                res.append(by_genre[g][layer]); added = True
        if not added:
            break
        layer += 1
    return res


def recommend(user_items, sims, books, popular_pool, owned=(), k=None, allowed=None):
    """Список рекомендаций для пользователя.
    user_items: {book: интерес}; sims: сходство (как hybrid_similarity);
    owned: книги, которые исключаются (уже куплены); allowed: множество допустимых книг.
    Возвращает [(book_id, score, reason_book_id|None)], причина None = «популярное»."""
    k = config.K if k is None else k
    history = {b: v for b, v in user_items.items() if v >= POSITIVE}
    scores = defaultdict(float)
    reason = {}
    best_contrib = {}
    for b, w in history.items():
        for (o, cf, cb, s) in sims.get(b, []):
            if o in owned or (allowed is not None and o not in allowed):
                continue
            c = w * s
            scores[o] += c
            if c > best_contrib.get(o, 0):
                best_contrib[o] = c
                reason[o] = b
    total_w = sum(history.values()) or 1
    ranked = sorted(scores.items(), key=lambda x: -x[1])
    res = [(b, sc / total_w, reason[b]) for b, sc in ranked[:k]]
    if len(res) < k:                       # дополняем популярными
        have = {r[0] for r in res}
        for b in popular_pool:
            if b not in have and b not in owned and (allowed is None or b in allowed):
                res.append((b, 0.0, None))
                have.add(b)
            if len(res) >= k:
                break
    return res


# ---------------------------------------------------------------- оценка качества
def evaluate(ratings, events, books, k=None, holdout=0.2, min_positive=4, alpha=None):
    """Оффлайн-оценка Precision@k и Recall@k на отложенной части истории.
    Для каждого пользователя скрывается часть его «понравившихся» книг (интерес >= 4),
    сходство считается по оставшимся данным."""
    k = config.K if k is None else k
    full = build_interests(ratings, events)
    hidden = {}
    train_ratings = list(ratings)
    train_events = list(events)
    for u, items in full.items():
        pos = sorted(b for b, v in items.items() if v >= 4)
        if len(pos) < min_positive:
            continue
        rnd = random.Random(u)
        rnd.shuffle(pos)
        n_hide = max(1, int(round(len(pos) * holdout)))
        hidden[u] = set(pos[:n_hide])
    hide_pairs = {(u, b) for u, s in hidden.items() for b in s}
    train_ratings = [r for r in ratings if (r[0], r[1]) not in hide_pairs]
    train_events = [e for e in events if (e[0], e[1]) not in hide_pairs]
    train = build_interests(train_ratings, train_events)
    sims = hybrid_similarity(train, books, alpha=alpha)
    pop_all = popular_books(train, books, limit=len(books))
    res = {"users": 0, "p_hybrid": 0.0, "r_hybrid": 0.0, "p_pop": 0.0, "r_pop": 0.0}
    for u, T in hidden.items():
        items = train.get(u, {})
        owned = {b for b, v in items.items() if v >= POSITIVE}
        recs = [b for b, _, _ in recommend(items, sims, books, pop_all, owned=owned, k=k)]
        pop = [b for b in pop_all if b not in owned][:k]
        res["users"] += 1
        res["p_hybrid"] += len(set(recs) & T) / k
        res["r_hybrid"] += len(set(recs) & T) / len(T)
        res["p_pop"] += len(set(pop) & T) / k
        res["r_pop"] += len(set(pop) & T) / len(T)
    n = max(res["users"], 1)
    for key in ("p_hybrid", "r_hybrid", "p_pop", "r_pop"):
        res[key] = res[key] / n
    res["k"] = k
    return res
