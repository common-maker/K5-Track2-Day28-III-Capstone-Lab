\getenv cdc_pw CDC_PASSWORD
CREATE ROLE cdc LOGIN REPLICATION PASSWORD :'cdc_pw';
\getenv ingest_pw INGEST_DB_PASSWORD
CREATE ROLE ingest LOGIN PASSWORD :'ingest_pw';
\getenv agent_app_pw APP_DB_PASSWORD
CREATE ROLE agent_app LOGIN PASSWORD :'agent_app_pw';
\getenv airflow_pw AIRFLOW_DB_PASSWORD
CREATE ROLE airflow LOGIN PASSWORD :'airflow_pw';
\getenv litellm_pw LITELLM_DB_PASSWORD
CREATE ROLE litellm LOGIN PASSWORD :'litellm_pw';
\getenv langfuse_pw LANGFUSE_DB_PASSWORD
CREATE ROLE langfuse LOGIN PASSWORD :'langfuse_pw';
\getenv agent_state_pw AGENT_DB_PASSWORD
CREATE ROLE agent_state LOGIN PASSWORD :'agent_state_pw';
CREATE DATABASE airflow OWNER airflow;
CREATE DATABASE litellm OWNER litellm;
CREATE DATABASE langfuse OWNER langfuse;
CREATE DATABASE agent OWNER agent_state;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA crm;
CREATE SCHEMA erp;
CREATE SCHEMA serving;
CREATE TABLE crm.accounts (
 id text PRIMARY KEY, display_name text NOT NULL, region text NOT NULL,
 segment text NOT NULL CHECK (segment IN ('sme','mid','enterprise')),
 status text NOT NULL CHECK (status IN ('active','paused','pending')),
 credit_vnd bigint NOT NULL CHECK (credit_vnd >= 0), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE erp.orders (
 id text PRIMARY KEY, account_id text NOT NULL REFERENCES crm.accounts,
 amount_vnd bigint NOT NULL CHECK (amount_vnd >= 0),
 status text NOT NULL CHECK (status IN ('draft','confirmed','paid')), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE erp.credit_requests (
 id text PRIMARY KEY, account_id text NOT NULL REFERENCES crm.accounts,
 requested_vnd bigint NOT NULL CHECK (requested_vnd > 0), reason text NOT NULL,
 status text NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted','approved','rejected')),
 idempotency_key text NOT NULL UNIQUE, updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE serving.account_features (
 account_id text PRIMARY KEY, display_name text, region text, segment text, status text,
 credit_vnd bigint, confirmed_orders_count bigint, confirmed_total_vnd bigint,
 open_credit_requests_count bigint, gold_version bigint, updated_at timestamptz
);
GRANT USAGE ON SCHEMA crm,erp TO cdc,agent_app;
GRANT SELECT ON ALL TABLES IN SCHEMA crm,erp TO cdc,agent_app;
GRANT INSERT ON erp.credit_requests TO agent_app;
GRANT USAGE ON SCHEMA serving TO ingest,agent_app;
GRANT SELECT ON serving.account_features TO agent_app;
GRANT SELECT,INSERT,UPDATE,DELETE ON serving.account_features TO ingest;
CREATE PUBLICATION day28_publication FOR TABLE crm.accounts,erp.orders,erp.credit_requests;
