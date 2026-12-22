-- Runs once when the Postgres volume is first created.
-- One server, separate databases: app data, n8n's own state, and tests.
CREATE DATABASE n8n;
CREATE DATABASE jobtrail_test;
