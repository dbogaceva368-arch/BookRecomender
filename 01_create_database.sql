/* =====================================================================
   Система рекомендаций для книжного интернет-магазина
   Скрипт 1 из 2: создание базы данных и таблиц (Microsoft SQL Server)
   Запускать в SQL Server Management Studio (SSMS): Файл -> Открыть -> Файл,
   затем нажать «Выполнить» (F5).
   ===================================================================== */
USE master;
GO
IF DB_ID(N'BookRecommender') IS NOT NULL
BEGIN
    ALTER DATABASE BookRecommender SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
    DROP DATABASE BookRecommender;
END
GO
CREATE DATABASE BookRecommender COLLATE Cyrillic_General_CI_AS;
GO
USE BookRecommender;
GO

/* ---------- Авторы ---------- */
CREATE TABLE dbo.Авторы (
    Id        INT IDENTITY(1,1) NOT NULL,
    FullName  NVARCHAR(150)     NOT NULL,
    Biography NVARCHAR(MAX)     NULL,
    CONSTRAINT PK_Авторы PRIMARY KEY (Id)
);
GO

/* ---------- Жанры ---------- */
CREATE TABLE dbo.Жанры (
    Id          INT IDENTITY(1,1) NOT NULL,
    Name        NVARCHAR(100)     NOT NULL,
    Description NVARCHAR(300)     NULL,
    CONSTRAINT PK_Жанры PRIMARY KEY (Id),
    CONSTRAINT UQ_Жанры_Name UNIQUE (Name)
);
GO

/* ---------- Пользователи ---------- */
CREATE TABLE dbo.Пользователи (
    Id               INT IDENTITY(1,1) NOT NULL,
    FullName         NVARCHAR(150)     NOT NULL,
    Email            NVARCHAR(100)     NOT NULL,
    PasswordHash     NVARCHAR(200)     NOT NULL,
    [Role]           NVARCHAR(20)      NOT NULL,
    RegistrationDate DATETIME          NOT NULL CONSTRAINT DF_Пользователи_RegDate DEFAULT (GETDATE()),
    CONSTRAINT PK_Пользователи PRIMARY KEY (Id),
    CONSTRAINT UQ_Пользователи_Email UNIQUE (Email),
    CONSTRAINT CK_Пользователи_Role CHECK ([Role] IN (N'Customer', N'Manager', N'Admin'))
);
GO

/* ---------- Книги ---------- */
CREATE TABLE dbo.Книги (
    Id              INT IDENTITY(1,1) NOT NULL,
    AuthorId        INT               NOT NULL,
    GenreId         INT               NOT NULL,
    Title           NVARCHAR(200)     NOT NULL,
    Publisher       NVARCHAR(150)     NULL,
    PublicationYear INT               NULL,
    Isbn            NVARCHAR(20)      NULL,
    Price           DECIMAL(10,2)     NOT NULL,
    Stock           INT               NOT NULL CONSTRAINT DF_Книги_Stock DEFAULT (0),
    Description     NVARCHAR(MAX)     NULL,
    CONSTRAINT PK_Книги PRIMARY KEY (Id),
    CONSTRAINT FK_Книги_Авторы FOREIGN KEY (AuthorId) REFERENCES dbo.Авторы (Id),
    CONSTRAINT FK_Книги_Жанры  FOREIGN KEY (GenreId)  REFERENCES dbo.Жанры (Id),
    CONSTRAINT CK_Книги_Price CHECK (Price >= 0),
    CONSTRAINT CK_Книги_Stock CHECK (Stock >= 0),
    CONSTRAINT CK_Книги_Year  CHECK (PublicationYear IS NULL OR PublicationYear BETWEEN 1000 AND 2100)
);
GO
CREATE UNIQUE INDEX UX_Книги_Isbn ON dbo.Книги (Isbn) WHERE Isbn IS NOT NULL;
CREATE INDEX IX_Книги_AuthorId ON dbo.Книги (AuthorId);
CREATE INDEX IX_Книги_GenreId  ON dbo.Книги (GenreId);
GO

/* ---------- Заказы ---------- */
CREATE TABLE dbo.Заказы (
    Id          INT IDENTITY(1,1) NOT NULL,
    UserId      INT               NOT NULL,
    OrderDate   DATETIME          NOT NULL CONSTRAINT DF_Заказы_Date DEFAULT (GETDATE()),
    Status      NVARCHAR(30)      NOT NULL CONSTRAINT DF_Заказы_Status DEFAULT (N'Новый'),
    TotalAmount DECIMAL(10,2)     NOT NULL,
    CONSTRAINT PK_Заказы PRIMARY KEY (Id),
    CONSTRAINT FK_Заказы_Пользователи FOREIGN KEY (UserId) REFERENCES dbo.Пользователи (Id),
    CONSTRAINT CK_Заказы_Status CHECK (Status IN (N'Новый', N'Оплачен', N'Отправлен', N'Выполнен', N'Отменен')),
    CONSTRAINT CK_Заказы_Total CHECK (TotalAmount >= 0)
);
GO
CREATE INDEX IX_Заказы_UserId ON dbo.Заказы (UserId);
GO

/* ---------- Позиции заказа ---------- */
CREATE TABLE dbo.ПозицииЗаказа (
    Id        INT IDENTITY(1,1) NOT NULL,
    OrderId   INT               NOT NULL,
    BookId    INT               NOT NULL,
    Quantity  INT               NOT NULL,
    UnitPrice DECIMAL(10,2)     NOT NULL,
    CONSTRAINT PK_ПозицииЗаказа PRIMARY KEY (Id),
    CONSTRAINT FK_ПозицииЗаказа_Заказы FOREIGN KEY (OrderId) REFERENCES dbo.Заказы (Id) ON DELETE CASCADE,
    CONSTRAINT FK_ПозицииЗаказа_Книги  FOREIGN KEY (BookId)  REFERENCES dbo.Книги (Id),
    CONSTRAINT CK_ПозицииЗаказа_Qty CHECK (Quantity > 0),
    CONSTRAINT CK_ПозицииЗаказа_Price CHECK (UnitPrice >= 0)
);
GO
CREATE INDEX IX_ПозицииЗаказа_OrderId ON dbo.ПозицииЗаказа (OrderId);
CREATE INDEX IX_ПозицииЗаказа_BookId  ON dbo.ПозицииЗаказа (BookId);
GO

/* ---------- Оценки книг ---------- */
CREATE TABLE dbo.Оценки (
    Id         INT IDENTITY(1,1) NOT NULL,
    UserId     INT               NOT NULL,
    BookId     INT               NOT NULL,
    [Value]    INT               NOT NULL,
    RatingDate DATETIME          NOT NULL CONSTRAINT DF_Оценки_Date DEFAULT (GETDATE()),
    CONSTRAINT PK_Оценки PRIMARY KEY (Id),
    CONSTRAINT FK_Оценки_Пользователи FOREIGN KEY (UserId) REFERENCES dbo.Пользователи (Id) ON DELETE CASCADE,
    CONSTRAINT FK_Оценки_Книги FOREIGN KEY (BookId) REFERENCES dbo.Книги (Id) ON DELETE CASCADE,
    CONSTRAINT UQ_Оценки_User_Book UNIQUE (UserId, BookId),
    CONSTRAINT CK_Оценки_Value CHECK ([Value] BETWEEN 1 AND 5)
);
GO
CREATE INDEX IX_Оценки_BookId ON dbo.Оценки (BookId);
GO

/* ---------- События пользователей (журнал действий) ---------- */
CREATE TABLE dbo.СобытияПользователей (
    Id        INT IDENTITY(1,1) NOT NULL,
    UserId    INT               NOT NULL,
    BookId    INT               NOT NULL,
    EventType NVARCHAR(20)      NOT NULL,
    EventDate DATETIME          NOT NULL CONSTRAINT DF_СобытияПользователей_Date DEFAULT (GETDATE()),
    CONSTRAINT PK_СобытияПользователей PRIMARY KEY (Id),
    CONSTRAINT FK_СобытияПользователей_Пользователи FOREIGN KEY (UserId) REFERENCES dbo.Пользователи (Id) ON DELETE CASCADE,
    CONSTRAINT FK_СобытияПользователей_Книги FOREIGN KEY (BookId) REFERENCES dbo.Книги (Id) ON DELETE CASCADE,
    CONSTRAINT CK_СобытияПользователей_Type CHECK (EventType IN (N'View', N'AddToCart', N'Purchase'))
);
GO
CREATE INDEX IX_СобытияПользователей_UserId ON dbo.СобытияПользователей (UserId);
CREATE INDEX IX_СобытияПользователей_BookId ON dbo.СобытияПользователей (BookId);
GO

/* ---------- Сходство книг (заполняется при пересчете рекомендаций) ---------- */
CREATE TABLE dbo.СходствоКниг (
    Id            INT IDENTITY(1,1) NOT NULL,
    BookId        INT               NOT NULL,
    SimilarBookId INT               NOT NULL,
    CfScore       FLOAT             NOT NULL CONSTRAINT DF_BookSim_Cf DEFAULT (0),
    CbScore       FLOAT             NOT NULL CONSTRAINT DF_BookSim_Cb DEFAULT (0),
    Score         FLOAT             NOT NULL CONSTRAINT DF_BookSim_Score DEFAULT (0),
    CONSTRAINT PK_СходствоКниг PRIMARY KEY (Id),
    CONSTRAINT FK_BookSim_Book    FOREIGN KEY (BookId)        REFERENCES dbo.Книги (Id),
    CONSTRAINT FK_BookSim_Similar FOREIGN KEY (SimilarBookId) REFERENCES dbo.Книги (Id),
    CONSTRAINT UQ_BookSim_Pair UNIQUE (BookId, SimilarBookId),
    CONSTRAINT CK_BookSim_Diff CHECK (BookId <> SimilarBookId)
);
GO
CREATE INDEX IX_BookSim_BookId ON dbo.СходствоКниг (BookId);
GO

SELECT TABLE_NAME AS [Созданные таблицы] FROM INFORMATION_SCHEMA.TABLES ORDER BY TABLE_NAME;
GO
