DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'shield_migrator') THEN
        CREATE ROLE shield_migrator LOGIN PASSWORD 'local_migrator_dev';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'shield_runtime') THEN
        CREATE ROLE shield_runtime LOGIN PASSWORD 'local_runtime_dev';
    END IF;
END
$$;

SELECT 'CREATE DATABASE shield_local OWNER shield_migrator'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'shield_local')\gexec

\c shield_local
REVOKE ALL ON DATABASE shield_local FROM PUBLIC;
GRANT CONNECT ON DATABASE shield_local TO shield_runtime;
