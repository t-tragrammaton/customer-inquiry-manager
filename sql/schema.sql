-- Run against the inquiries database as the Microsoft Entra SQL administrator.
-- Replace {{MANAGED_IDENTITY_NAME}} with the Function App user-assigned identity name.
-- Keeps the original CustomerInquiries table and adds Inventory.

IF OBJECT_ID(N'dbo.CustomerInquiries', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.CustomerInquiries (
        TicketId UNIQUEIDENTIFIER NOT NULL CONSTRAINT PK_CustomerInquiries PRIMARY KEY,
        CustomerEmail NVARCHAR(320) NOT NULL,
        Message NVARCHAR(MAX) NOT NULL,
        Priority NVARCHAR(10) NOT NULL,
        Category NVARCHAR(20) NOT NULL,
        Classifier NVARCHAR(40) NOT NULL,
        CreatedAt DATETIME2 NOT NULL CONSTRAINT DF_CustomerInquiries_CreatedAt DEFAULT SYSUTCDATETIME(),
        CONSTRAINT CK_CustomerInquiries_Priority CHECK (Priority IN (N'High', N'Med', N'Low')),
        CONSTRAINT CK_CustomerInquiries_Category CHECK (Category IN (N'Billing', N'Tech', N'Sales'))
    );
END
GO

IF OBJECT_ID(N'dbo.Inventory', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.Inventory (
        ItemId INT IDENTITY(1, 1) NOT NULL CONSTRAINT PK_Inventory PRIMARY KEY,
        ItemName NVARCHAR(200) NOT NULL,
        CurrentStock INT NOT NULL,
        DailySalesRate FLOAT NOT NULL,
        ReorderLevel INT NOT NULL
    );
END
GO

IF NOT EXISTS (SELECT 1 FROM dbo.Inventory)
BEGIN
    INSERT INTO dbo.Inventory (ItemName, CurrentStock, DailySalesRate, ReorderLevel)
    VALUES
        (N'Wireless Mouse', 12, 4.0, 15),
        (N'USB-C Hub', 8, 2.5, 10),
        (N'Laptop Stand', 40, 1.5, 12),
        (N'Mechanical Keyboard', 5, 3.0, 8),
        (N'Webcam', 22, 1.0, 10);
END
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.database_principals
    WHERE name = N'{{MANAGED_IDENTITY_NAME}}'
)
BEGIN
    CREATE USER [{{MANAGED_IDENTITY_NAME}}] FROM EXTERNAL PROVIDER;
END
GO

GRANT INSERT ON OBJECT::dbo.CustomerInquiries TO [{{MANAGED_IDENTITY_NAME}}];
GRANT SELECT ON OBJECT::dbo.Inventory TO [{{MANAGED_IDENTITY_NAME}}];
GO
