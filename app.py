# -*- coding: utf-8 -*-
"""Система рекомендаций для книжного интернет-магазина (Flask + SQL Server)."""
import datetime
from collections import defaultdict
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort, g)
from werkzeug.security import generate_password_hash, check_password_hash

import config
import recommender as rec
from db import get_db, close_db

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.teardown_appcontext(close_db)

ROLE_NAMES = {"Customer": "Покупатель", "Manager": "Менеджер", "Admin": "Администратор"}
STATUSES = ["Новый", "Оплачен", "Отправлен", "Выполнен", "Отменен"]

BOOK_SELECT = (
    "SELECT b.Id, b.Title, b.AuthorId, b.GenreId, b.Publisher, b.PublicationYear, b.Isbn, "
    "b.Price, b.Stock, b.Description, a.FullName AS Author, g.Name AS Genre "
    "FROM Книги b JOIN Авторы a ON a.Id = b.AuthorId JOIN Жанры g ON g.Id = b.GenreId"
)


# ------------------------------------------------------------------ вспомогательное
def now():
    return datetime.datetime.now().replace(microsecond=0)


def current_user():
    if "user" not in g:
        g.user = None
        uid = session.get("user_id")
        if uid:
            g.user = get_db().one("SELECT Id, FullName, Email, [Role] FROM Пользователи WHERE Id = ?", (uid,))
            if g.user is None:
                session.clear()
    return g.user


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if current_user() is None:
            flash("Для этого действия нужно войти в систему.", "err")
            return redirect(url_for("login", next=request.path))
        return f(*a, **kw)
    return wrapper


def roles_required(*roles):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **kw):
            u = current_user()
            if u is None:
                flash("Для этого действия нужно войти в систему.", "err")
                return redirect(url_for("login", next=request.path))
            if u["Role"] not in roles:
                abort(403)
            return f(*a, **kw)
        return wrapper
    return deco


@app.context_processor
def inject():
    cart = session.get("cart", {})
    return dict(user=current_user(), cart_count=sum(cart.values()), ROLE_NAMES=ROLE_NAMES, STATUSES=STATUSES)


@app.template_filter("money")
def money(v):
    return "{:,.0f} ₽".format(float(v or 0)).replace(",", " ")


@app.template_filter("dt")
def fmt_dt(v):
    if isinstance(v, str):
        try:
            v = datetime.datetime.strptime(v[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return v
    return v.strftime("%d.%m.%Y %H:%M") if v else ""


@app.errorhandler(403)
def err403(e):
    return render_template("error.html", code=403, text="Недостаточно прав для просмотра этой страницы."), 403


@app.errorhandler(404)
def err404(e):
    return render_template("error.html", code=404, text="Страница не найдена."), 404


def all_books(db):
    books = db.q(BOOK_SELECT + " ORDER BY b.Title")
    stats = {r["BookId"]: r for r in db.q(
        "SELECT BookId, AVG(1.0 * [Value]) AS Avg, COUNT(*) AS Cnt FROM Оценки GROUP BY BookId")}
    for b in books:
        s = stats.get(b["BookId"] if "BookId" in b else b["Id"])
        b["Avg"] = round(s["Avg"], 1) if s else None
        b["Cnt"] = s["Cnt"] if s else 0
    return books


def log_event(db, user, book_id, etype):
    """Журнал действий покупателя (только для роли «Покупатель»)."""
    if not user or user["Role"] != "Customer":
        return
    if etype == "View":
        cutoff = now() - datetime.timedelta(minutes=10)
        c = db.one("SELECT COUNT(*) AS c FROM СобытияПользователей WHERE UserId = ? AND BookId = ? "
                   "AND EventType = ? AND EventDate > ?", (user["Id"], book_id, "View", cutoff))
        if c and c["c"]:
            return
    db.ex("INSERT INTO СобытияПользователей (UserId, BookId, EventType, EventDate) VALUES (?, ?, ?, ?)",
          (user["Id"], book_id, etype, now()))
    db.commit()


def load_sims(db, ids):
    sims = defaultdict(list)
    ids = list(ids)
    if not ids:
        return sims
    ph = ",".join("?" * len(ids))
    for r in db.q("SELECT BookId, SimilarBookId, CfScore, CbScore, Score FROM СходствоКниг "
                  "WHERE BookId IN (%s)" % ph, ids):
        sims[r["BookId"]].append((r["SimilarBookId"], r["CfScore"], r["CbScore"], r["Score"]))
    return sims


def owned_books(db, uid):
    rows = db.q("SELECT BookId FROM СобытияПользователей WHERE UserId = ? AND EventType = ? "
                "UNION SELECT oi.BookId FROM ПозицииЗаказа oi JOIN Заказы o ON o.Id = oi.OrderId "
                "WHERE o.UserId = ?", (uid, "Purchase", uid))
    return {r["BookId"] for r in rows}


def recommendations_for(db, user, books):
    """Возвращает [(книга, причина)] для главной страницы."""
    by_id = {b["Id"]: b for b in books}
    all_int = rec.load_interests(db)
    pool = rec.popular_books(all_int, books, limit=len(books))
    in_stock = {b["Id"] for b in books if b["Stock"] > 0}
    if user and user["Role"] == "Customer":
        items = all_int.get(user["Id"], {})
        owned = owned_books(db, user["Id"])
        hist = [b for b, v in items.items() if v >= rec.POSITIVE]
        sims = load_sims(db, hist)
        res = rec.recommend(items, sims, books, pool, owned=owned, allowed=in_stock)
    else:
        res = [(b, 0.0, None) for b in pool if b in in_stock][:config.K]
    out = []
    for bid, score, why in res:
        reason = "Популярное у покупателей"
        if why is not None and why in by_id:
            reason = "Потому что вам понравилась книга «%s»" % by_id[why]["Title"]
        out.append((by_id[bid], reason))
    return out


# ------------------------------------------------------------------ покупатель
@app.route("/")
def index():
    db = get_db()
    books = all_books(db)
    user = current_user()
    recs = recommendations_for(db, user, books)
    personal = bool(user and user["Role"] == "Customer"
                    and any(v >= rec.POSITIVE for v in rec.load_interests(db, user["Id"]).get(user["Id"], {}).values()))
    return render_template("index.html", recs=recs, personal=personal)


@app.route("/catalog")
def catalog():
    db = get_db()
    books = all_books(db)
    q = request.args.get("q", "").strip().lower()
    genre = request.args.get("genre", "")
    if q:
        books = [b for b in books if q in b["Title"].lower() or q in b["Author"].lower()]
    if genre.isdigit():
        books = [b for b in books if b["GenreId"] == int(genre)]
    genres = db.q("SELECT Id, Name FROM Жанры ORDER BY Name")
    return render_template("catalog.html", books=books, genres=genres, q=request.args.get("q", ""), genre=genre)


@app.route("/book/<int:book_id>")
def book(book_id):
    db = get_db()
    b = db.one(BOOK_SELECT + " WHERE b.Id = ?", (book_id,))
    if b is None:
        abort(404)
    user = current_user()
    log_event(db, user, book_id, "View")
    st = db.one("SELECT AVG(1.0 * [Value]) AS Avg, COUNT(*) AS Cnt FROM Оценки WHERE BookId = ?", (book_id,))
    b["Avg"] = round(st["Avg"], 1) if st and st["Avg"] is not None else None
    b["Cnt"] = st["Cnt"] if st else 0
    my = None
    if user:
        r = db.one("SELECT [Value] AS V FROM Оценки WHERE UserId = ? AND BookId = ?", (user["Id"], book_id))
        my = r["V"] if r else None
    sims = load_sims(db, [book_id]).get(book_id, [])
    sims = sorted(sims, key=lambda x: -x[3])[:5]
    if sims:
        ids = [s[0] for s in sims]
        ph = ",".join("?" * len(ids))
        found = {x["Id"]: x for x in db.q(BOOK_SELECT + " WHERE b.Id IN (%s)" % ph, ids)}
        similar = [found[i] for i in ids if i in found]
    else:                                   # сходство еще не рассчитано: книги того же жанра
        similar = db.q(BOOK_SELECT + " WHERE b.GenreId = ? AND b.Id <> ? ORDER BY b.Title", (b["GenreId"], book_id))[:5]
    return render_template("book.html", b=b, my=my, similar=similar, calculated=bool(sims))


@app.route("/book/<int:book_id>/rate", methods=["POST"])
@login_required
def rate(book_id):
    db = get_db()
    try:
        value = int(request.form.get("value", ""))
    except ValueError:
        value = 0
    if not 1 <= value <= 5:
        flash("Оценка должна быть от 1 до 5.", "err")
        return redirect(url_for("book", book_id=book_id))
    if db.one("SELECT Id FROM Книги WHERE Id = ?", (book_id,)) is None:
        abort(404)
    uid = current_user()["Id"]
    if db.one("SELECT Id FROM Оценки WHERE UserId = ? AND BookId = ?", (uid, book_id)):
        db.ex("UPDATE Оценки SET [Value] = ?, RatingDate = ? WHERE UserId = ? AND BookId = ?", (value, now(), uid, book_id))
    else:
        db.ex("INSERT INTO Оценки (UserId, BookId, [Value], RatingDate) VALUES (?, ?, ?, ?)", (uid, book_id, value, now()))
    db.commit()
    flash("Спасибо! Ваша оценка сохранена.", "ok")
    return redirect(url_for("book", book_id=book_id))


@app.route("/cart")
def cart():
    db = get_db()
    cart_ = session.get("cart", {})
    items, total = [], 0
    for sid, qty in cart_.items():
        b = db.one(BOOK_SELECT + " WHERE b.Id = ?", (int(sid),))
        if b:
            b["Qty"] = qty
            b["Sum"] = b["Price"] * qty
            total += b["Sum"]
            items.append(b)
    return render_template("cart.html", items=items, total=total)


@app.route("/cart/add/<int:book_id>", methods=["POST"])
def cart_add(book_id):
    db = get_db()
    b = db.one("SELECT Id, Stock FROM Книги WHERE Id = ?", (book_id,))
    if b is None:
        abort(404)
    cart_ = session.get("cart", {})
    cur = cart_.get(str(book_id), 0)
    if cur + 1 > b["Stock"]:
        flash("Недостаточно книг на складе.", "err")
    else:
        cart_[str(book_id)] = cur + 1
        session["cart"] = cart_
        log_event(db, current_user(), book_id, "AddToCart")
        flash("Книга добавлена в корзину.", "ok")
    return redirect(request.form.get("back") or url_for("book", book_id=book_id))


@app.route("/cart/remove/<int:book_id>", methods=["POST"])
def cart_remove(book_id):
    cart_ = session.get("cart", {})
    cart_.pop(str(book_id), None)
    session["cart"] = cart_
    return redirect(url_for("cart"))


@app.route("/cart/checkout", methods=["POST"])
@login_required
def checkout():
    db = get_db()
    cart_ = session.get("cart", {})
    if not cart_:
        flash("Корзина пуста.", "err")
        return redirect(url_for("cart"))
    user = current_user()
    try:
        lines, total = [], 0
        for sid, qty in cart_.items():
            b = db.one("SELECT Id, Title, Price, Stock FROM Книги WHERE Id = ?", (int(sid),))
            if b is None or qty > b["Stock"]:
                raise ValueError("Книги «%s» недостаточно на складе." % (b["Title"] if b else sid))
            lines.append((b, qty))
            total += b["Price"] * qty
        oid = db.insert("INSERT INTO Заказы (UserId, OrderDate, Status, TotalAmount) VALUES (?, ?, ?, ?)",
                        (user["Id"], now(), "Новый", total))
        for b, qty in lines:
            db.ex("INSERT INTO ПозицииЗаказа (OrderId, BookId, Quantity, UnitPrice) VALUES (?, ?, ?, ?)",
                  (oid, b["Id"], qty, b["Price"]))
            if db.ex("UPDATE Книги SET Stock = Stock - ? WHERE Id = ? AND Stock >= ?", (qty, b["Id"], qty)) != 1:
                raise ValueError("Книги «%s» недостаточно на складе." % b["Title"])
            if user["Role"] == "Customer":
                db.ex("INSERT INTO СобытияПользователей (UserId, BookId, EventType, EventDate) VALUES (?, ?, ?, ?)",
                      (user["Id"], b["Id"], "Purchase", now()))
        db.commit()
    except ValueError as e:
        db.rollback()
        flash(str(e), "err")
        return redirect(url_for("cart"))
    session["cart"] = {}
    flash("Заказ №%s оформлен." % oid, "ok")
    return redirect(url_for("orders"))


@app.route("/orders")
@login_required
def orders():
    db = get_db()
    rows = db.q("SELECT Id, OrderDate, Status, TotalAmount FROM Заказы WHERE UserId = ? ORDER BY OrderDate DESC",
                (current_user()["Id"],))
    for o in rows:
        o["items"] = db.q("SELECT b.Id AS BookId, b.Title, oi.Quantity, oi.UnitPrice FROM ПозицииЗаказа oi "
                          "JOIN Книги b ON b.Id = oi.BookId WHERE oi.OrderId = ?", (o["Id"],))
    return render_template("orders.html", orders=rows)


# ------------------------------------------------------------------ вход / регистрация
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        pw2 = request.form.get("password2", "")
        err = None
        if not name:
            err = "Укажите ФИО."
        elif "@" not in email or "." not in email.split("@")[-1]:
            err = "Укажите корректный адрес электронной почты."
        elif len(pw) < 6:
            err = "Пароль должен содержать не менее 6 символов."
        elif pw != pw2:
            err = "Пароли не совпадают."
        db = get_db()
        if not err and db.one("SELECT Id FROM Пользователи WHERE Email = ?", (email,)):
            err = "Пользователь с таким адресом уже зарегистрирован."
        if err:
            flash(err, "err")
            return render_template("register.html", name=name, email=email)
        uid = db.insert("INSERT INTO Пользователи (FullName, Email, PasswordHash, [Role], RegistrationDate) "
                        "VALUES (?, ?, ?, ?, ?)", (name, email, generate_password_hash(pw, method="pbkdf2:sha256"), "Customer", now()))
        db.commit()
        session["user_id"] = uid
        flash("Регистрация выполнена.", "ok")
        return redirect(url_for("index"))
    return render_template("register.html", name="", email="")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        u = get_db().one("SELECT Id, PasswordHash FROM Пользователи WHERE Email = ?", (email,))
        if u and check_password_hash(u["PasswordHash"], pw):
            cart_ = session.get("cart", {})
            session.clear()
            session["user_id"] = u["Id"]
            session["cart"] = cart_
            nxt = request.args.get("next") or ""
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("index"))
        flash("Неверный адрес электронной почты или пароль.", "err")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


# ------------------------------------------------------------------ менеджер
@app.route("/manager/books")
@roles_required("Manager", "Admin")
def manager_books():
    return render_template("manager_books.html", books=all_books(get_db()))


def read_book_form(db):
    f = request.form
    data, err = {}, None
    data["Title"] = f.get("Title", "").strip()
    data["Publisher"] = f.get("Publisher", "").strip() or None
    data["Isbn"] = f.get("Isbn", "").strip() or None
    data["Description"] = f.get("Description", "").strip() or None
    try:
        data["AuthorId"] = int(f.get("AuthorId", ""))
        data["GenreId"] = int(f.get("GenreId", ""))
    except ValueError:
        err = "Выберите автора и жанр."
    try:
        data["Price"] = float(f.get("Price", "").replace(",", "."))
        data["Stock"] = int(f.get("Stock", ""))
    except ValueError:
        err = err or "Цена и остаток должны быть числами."
    year = f.get("PublicationYear", "").strip()
    try:
        data["PublicationYear"] = int(year) if year else None
    except ValueError:
        err = err or "Год издания должен быть числом."
    if not err:
        if not data["Title"]:
            err = "Укажите название книги."
        elif data["Price"] < 0 or data["Stock"] < 0:
            err = "Цена и остаток не могут быть отрицательными."
        elif data["PublicationYear"] is not None and not 1000 <= data["PublicationYear"] <= 2100:
            err = "Год издания должен быть от 1000 до 2100."
    if not err and data["Isbn"]:
        dup = db.one("SELECT Id FROM Книги WHERE Isbn = ?", (data["Isbn"],))
        if dup and str(dup["Id"]) != str(request.view_args.get("book_id", "")):
            err = "Книга с таким ISBN уже есть в каталоге."
    return data, err


@app.route("/manager/books/new", methods=["GET", "POST"])
@app.route("/manager/books/<int:book_id>/edit", methods=["GET", "POST"])
@roles_required("Manager", "Admin")
def book_form(book_id=None):
    db = get_db()
    authors = db.q("SELECT Id, FullName FROM Авторы ORDER BY FullName")
    genres = db.q("SELECT Id, Name FROM Жанры ORDER BY Name")
    b = db.one("SELECT * FROM Книги WHERE Id = ?", (book_id,)) if book_id else {}
    if book_id and b is None:
        abort(404)
    if request.method == "POST":
        data, err = read_book_form(db)
        if err:
            flash(err, "err")
            data["Id"] = book_id
            return render_template("book_form.html", b=data, authors=authors, genres=genres, edit=bool(book_id))
        cols = ["AuthorId", "GenreId", "Title", "Publisher", "PublicationYear", "Isbn", "Price", "Stock", "Description"]
        vals = [data[c] for c in cols]
        if book_id:
            db.ex("UPDATE Книги SET " + ", ".join(c + " = ?" for c in cols) + " WHERE Id = ?", vals + [book_id])
        else:
            db.insert("INSERT INTO Книги (" + ", ".join(cols) + ") VALUES (" + ", ".join("?" * len(cols)) + ")", vals)
        db.commit()
        flash("Данные книги сохранены.", "ok")
        return redirect(url_for("manager_books"))
    return render_template("book_form.html", b=b, authors=authors, genres=genres, edit=bool(book_id))


@app.route("/manager/books/<int:book_id>/delete", methods=["POST"])
@roles_required("Manager", "Admin")
def book_delete(book_id):
    db = get_db()
    try:
        db.ex("DELETE FROM СходствоКниг WHERE BookId = ? OR SimilarBookId = ?", (book_id, book_id))
        db.ex("DELETE FROM Книги WHERE Id = ?", (book_id,))
        db.commit()
        flash("Книга удалена.", "ok")
    except Exception:
        db.rollback()
        flash("Нельзя удалить книгу: она присутствует в заказах.", "err")
    return redirect(url_for("manager_books"))


DICTS = {
    "authors": dict(table="Авторы", title="Авторы", name="FullName",
                    fields=[("FullName", "ФИО автора", True), ("Biography", "Краткая биография", False)],
                    used="SELECT COUNT(*) AS c FROM Книги WHERE AuthorId = ?"),
    "genres": dict(table="Жанры", title="Жанры", name="Name",
                   fields=[("Name", "Название", True), ("Description", "Описание", False)],
                   used="SELECT COUNT(*) AS c FROM Книги WHERE GenreId = ?"),
}


def dict_cfg(kind):
    if kind not in DICTS:
        abort(404)
    return DICTS[kind]


@app.route("/manager/<kind>", methods=["GET", "POST"])
@roles_required("Manager", "Admin")
def manager_dict(kind):
    cfg = dict_cfg(kind)
    db = get_db()
    if request.method == "POST":
        vals = [request.form.get(f, "").strip() for f, _, _ in cfg["fields"]]
        if not vals[0]:
            flash("Заполните обязательное поле.", "err")
        else:
            try:
                db.insert("INSERT INTO %s (%s) VALUES (%s)" % (cfg["table"], ", ".join(f for f, _, _ in cfg["fields"]),
                          ", ".join("?" * len(vals))), [v or None for v in vals])
                db.commit()
                flash("Запись добавлена.", "ok")
            except Exception:
                db.rollback()
                flash("Такая запись уже существует.", "err")
        return redirect(url_for("manager_dict", kind=kind))
    rows = db.q("SELECT * FROM %s ORDER BY %s" % (cfg["table"], cfg["name"]))
    return render_template("manager_dict.html", kind=kind, cfg=cfg, rows=rows)


@app.route("/manager/<kind>/<int:rid>/edit", methods=["GET", "POST"])
@roles_required("Manager", "Admin")
def dict_edit(kind, rid):
    cfg = dict_cfg(kind)
    db = get_db()
    row = db.one("SELECT * FROM %s WHERE Id = ?" % cfg["table"], (rid,))
    if row is None:
        abort(404)
    if request.method == "POST":
        vals = [request.form.get(f, "").strip() for f, _, _ in cfg["fields"]]
        if not vals[0]:
            flash("Заполните обязательное поле.", "err")
        else:
            try:
                db.ex("UPDATE %s SET %s WHERE Id = ?" % (cfg["table"], ", ".join(f + " = ?" for f, _, _ in cfg["fields"])),
                      [v or None for v in vals] + [rid])
                db.commit()
                flash("Запись сохранена.", "ok")
                return redirect(url_for("manager_dict", kind=kind))
            except Exception:
                db.rollback()
                flash("Такая запись уже существует.", "err")
    return render_template("dict_edit.html", kind=kind, cfg=cfg, row=row)


@app.route("/manager/<kind>/<int:rid>/delete", methods=["POST"])
@roles_required("Manager", "Admin")
def dict_delete(kind, rid):
    cfg = dict_cfg(kind)
    db = get_db()
    if db.one(cfg["used"], (rid,))["c"]:
        flash("Нельзя удалить запись: с ней связаны книги.", "err")
    else:
        db.ex("DELETE FROM %s WHERE Id = ?" % cfg["table"], (rid,))
        db.commit()
        flash("Запись удалена.", "ok")
    return redirect(url_for("manager_dict", kind=kind))


@app.route("/manager/orders")
@roles_required("Manager", "Admin")
def manager_orders():
    db = get_db()
    rows = db.q("SELECT o.Id, o.OrderDate, o.Status, o.TotalAmount, u.FullName FROM Заказы o "
                "JOIN Пользователи u ON u.Id = o.UserId ORDER BY o.OrderDate DESC")
    for o in rows:
        o["items"] = db.q("SELECT b.Title, oi.Quantity FROM ПозицииЗаказа oi JOIN Книги b ON b.Id = oi.BookId "
                          "WHERE oi.OrderId = ?", (o["Id"],))
    return render_template("manager_orders.html", orders=rows)


@app.route("/manager/orders/<int:oid>/status", methods=["POST"])
@roles_required("Manager", "Admin")
def order_status(oid):
    db = get_db()
    new = request.form.get("status", "")
    o = db.one("SELECT Id, Status FROM Заказы WHERE Id = ?", (oid,))
    if o is None:
        abort(404)
    if new not in STATUSES:
        flash("Недопустимый статус.", "err")
    elif o["Status"] == "Отменен":
        flash("Отмененный заказ изменить нельзя.", "err")
    else:
        if new == "Отменен":                      # возврат книг на склад
            for it in db.q("SELECT BookId, Quantity FROM ПозицииЗаказа WHERE OrderId = ?", (oid,)):
                db.ex("UPDATE Книги SET Stock = Stock + ? WHERE Id = ?", (it["Quantity"], it["BookId"]))
        db.ex("UPDATE Заказы SET Status = ? WHERE Id = ?", (new, oid))
        db.commit()
        flash("Статус заказа №%s изменен." % oid, "ok")
    return redirect(url_for("manager_orders"))


# ------------------------------------------------------------------ администратор
@app.route("/admin/users", methods=["GET", "POST"])
@roles_required("Admin")
def admin_users():
    db = get_db()
    if request.method == "POST":                    # создание пользователя
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        role = request.form.get("role", "")
        if not name or "@" not in email or len(pw) < 6 or role not in ROLE_NAMES:
            flash("Проверьте данные: ФИО, адрес почты, пароль (от 6 символов) и роль.", "err")
        elif db.one("SELECT Id FROM Пользователи WHERE Email = ?", (email,)):
            flash("Пользователь с таким адресом уже существует.", "err")
        else:
            db.insert("INSERT INTO Пользователи (FullName, Email, PasswordHash, [Role], RegistrationDate) VALUES (?, ?, ?, ?, ?)",
                      (name, email, generate_password_hash(pw, method="pbkdf2:sha256"), role, now()))
            db.commit()
            flash("Пользователь создан.", "ok")
        return redirect(url_for("admin_users"))
    rows = db.q("SELECT Id, FullName, Email, [Role], RegistrationDate FROM Пользователи ORDER BY Id")
    return render_template("admin_users.html", rows=rows)


@app.route("/admin/users/<int:uid>/role", methods=["POST"])
@roles_required("Admin")
def user_role(uid):
    role = request.form.get("role", "")
    if uid == current_user()["Id"]:
        flash("Нельзя изменить собственную роль.", "err")
    elif role not in ROLE_NAMES:
        flash("Недопустимая роль.", "err")
    else:
        db = get_db()
        db.ex("UPDATE Пользователи SET [Role] = ? WHERE Id = ?", (role, uid))
        db.commit()
        flash("Роль изменена.", "ok")
    return redirect(url_for("admin_users"))


@app.route("/admin/users/<int:uid>/delete", methods=["POST"])
@roles_required("Admin")
def user_delete(uid):
    db = get_db()
    if uid == current_user()["Id"]:
        flash("Нельзя удалить собственную учетную запись.", "err")
    else:
        try:
            db.ex("DELETE FROM Пользователи WHERE Id = ?", (uid,))
            db.commit()
            flash("Пользователь удален.", "ok")
        except Exception:
            db.rollback()
            flash("Нельзя удалить пользователя: у него есть заказы.", "err")
    return redirect(url_for("admin_users"))


def load_all(db):
    books = db.q("SELECT Id, Title, Description, GenreId, AuthorId FROM Книги")
    ratings = [(r["UserId"], r["BookId"], r["Value"]) for r in db.q("SELECT UserId, BookId, [Value] FROM Оценки")]
    events = [(r["UserId"], r["BookId"], r["EventType"]) for r in db.q("SELECT UserId, BookId, EventType FROM СобытияПользователей")]
    return books, ratings, events


@app.route("/admin/recommendations", methods=["GET", "POST"])
@roles_required("Admin")
def admin_rec():
    db = get_db()
    metrics = None
    if request.method == "POST":
        books, ratings, events = load_all(db)
        if request.form.get("action") == "recalc":
            interests = rec.build_interests(ratings, events)
            sims = rec.hybrid_similarity(interests, books)
            rows = [(b, o, cf, cb, s) for b, lst in sims.items() for (o, cf, cb, s) in lst]
            db.ex("DELETE FROM СходствоКниг")
            db.many("INSERT INTO СходствоКниг (BookId, SimilarBookId, CfScore, CbScore, Score) VALUES (?, ?, ?, ?, ?)", rows)
            db.commit()
            flash("Рекомендации пересчитаны. Сохранено пар книг: %d." % len(rows), "ok")
            return redirect(url_for("admin_rec"))
        metrics = rec.evaluate(ratings, events, books)
    cnt = db.one("SELECT COUNT(*) AS c FROM СходствоКниг")["c"]
    return render_template("admin_rec.html", count=cnt, metrics=metrics)


if __name__ == "__main__":
    app.run(debug=True)
