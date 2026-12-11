-- Роли и права. Выполняется один раз при создании тома postgres.
-- Пароль dev-стенда; в проде роль создаётся вне репозитория.

CREATE ROLE app_user LOGIN PASSWORD 'app_password' NOSUPERUSER NOCREATEDB NOCREATEROLE;

GRANT USAGE ON SCHEMA public TO app_user;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO app_user;

-- Таблицы, которые создаст alembic от имени postgres, автоматически получают
-- права app_user. RLS при этом остаётся включённым: FORCE + отдельная роль.
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_user;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO app_user;
