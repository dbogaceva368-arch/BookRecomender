СИСТЕМА РЕКОМЕНДАЦИЙ ДЛЯ КНИЖНОГО ИНТЕРНЕТ-МАГАЗИНА (Flask + SQL Server)

1. Установка (один раз)
   Нужны: Python 3.10+, ODBC Driver 17 for SQL Server (как в проекте medsklad).
   В папке проекта:
       pip install -r requirements.txt

2. База данных
   В SSMS выполните по очереди 01_create_database.sql и 02_seed_data.sql.
   Должна появиться база BookRecommender.

3. Запуск (так же, как в medsklad)
       cd C:\путь\к\bookshop
       set BOOKS_MSSQL=DRIVER={ODBC Driver 17 for SQL Server};SERVER=DESKTOP-NLNIFUM;DATABASE=BookRecommender;Trusted_Connection=yes;TrustServerCertificate=yes
       python app.py
   Если переменная BOOKS_MSSQL не задана, используется строка из config.py
   (сервер DESKTOP-NLNIFUM, база BookRecommender). Откройте http://127.0.0.1:5000

4. Учетные записи (пароль у всех: Pass1234)
   admin@bookshop.local      - Администратор
   manager1@bookshop.local   - Менеджер
   reader1@example.com       - Покупатель (reader1 ... reader40)

5. Первый запуск
   Войдите как администратор -> «Рекомендации (админ)» -> «Пересчитать рекомендации».
   После этого блок «Похожие книги» и персональные подборки используют рассчитанное сходство.
   Кнопка «Оценить качество» показывает Precision@10 и Recall@10.

Файлы: app.py (маршруты), recommender.py (алгоритмы), db.py (доступ к БД),
config.py (настройки), templates/ (страницы), static/ (стили).
