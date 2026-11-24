DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trustpay_migrator') THEN
        CREATE ROLE trustpay_migrator LOGIN PASSWORD 'local_migrator_dev';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trustpay_runtime') THEN
        CREATE ROLE trustpay_runtime LOGIN PASSWORD 'local_runtime_dev';
    END IF;
END
$$;

SELECT 'CREATE DATABASE trustpay_local OWNER trustpay_migrator'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'trustpay_local')\gexec

\c trustpay_local
REVOKE ALL ON DATABASE trustpay_local FROM PUBLIC;
GRANT CONNECT ON DATABASE trustpay_local TO trustpay_runtime;
