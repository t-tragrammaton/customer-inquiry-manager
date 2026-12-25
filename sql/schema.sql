-- Run against the inquiries database as the Microsoft Entra SQL administrator.
-- Replace {{MANAGED_IDENTITY_NAME}} with the Function App user-assigned identity name.

IF OBJECT_ID(N'dbo.CustomerInquiries', N'U') IS NOT NULL
BEGIN
    DROP TABLE dbo.CustomerInquiries;
END
GO

IF OBJECT_ID(N'dbo.Inventory', N'U') IS NOT NULL
BEGIN
    DROP TABLE dbo.Inventory;
END
GO

CREATE TABLE dbo.Inventory (
    ItemId INT IDENTITY(1, 1) NOT NULL CONSTRAINT PK_Inventory PRIMARY KEY,
    ItemName NVARCHAR(200) NOT NULL,
    CurrentStock INT NOT NULL,
    DailySalesRate FLOAT NOT NULL,
    ReorderLevel INT NOT NULL
);
GO

INSERT INTO dbo.Inventory (ItemName, CurrentStock, DailySalesRate, ReorderLevel)
VALUES
    (N'Wireless Mouse', 12, 4.0, 15),
    (N'USB-C Hub', 8, 2.5, 10),
    (N'Laptop Stand', 40, 1.5, 12),
    (N'Mechanical Keyboard', 5, 3.0, 8),
    (N'Webcam', 22, 1.0, 10);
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

GRANT SELECT ON OBJECT::dbo.Inventory TO [{{MANAGED_IDENTITY_NAME}}];
GO
