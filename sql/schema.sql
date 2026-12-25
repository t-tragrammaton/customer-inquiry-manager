-- Run against the inquiries database as the Microsoft Entra SQL administrator.
-- Replace {{MANAGED_IDENTITY_NAME}} with the Function App user-assigned identity name.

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
GO
