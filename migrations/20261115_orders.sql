-- Orders table read by the order lookup tool. Schema only: demo rows and the development
-- read-only role live in db/init/003_orders.sql and are never applied by the deploy.
CREATE TABLE IF NOT EXISTS orders (
    order_number VARCHAR(40) PRIMARY KEY,
    status VARCHAR(30) NOT NULL,
    total NUMERIC(12, 2) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
