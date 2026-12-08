\set ON_ERROR_STOP on
\if :{?banking_schema}
\else
    \set banking_schema trustchain_bank
\endif

-- Run as the owner of a restored, isolated Banking schema. Create the dedicated
-- trustchain_banking_runtime login separately, without administrative memberships.
BEGIN;
REVOKE ALL ON SCHEMA :"banking_schema" FROM PUBLIC;
REVOKE ALL ON TABLE
    :"banking_schema".network, :"banking_schema".events, :"banking_schema".owners,
    :"banking_schema".receipts, :"banking_schema".engine_checkpoints,
    :"banking_schema".payment_keys, :"banking_schema".archived_transactions
    FROM PUBLIC;

GRANT USAGE ON SCHEMA :"banking_schema" TO trustchain_banking_runtime;
GRANT SELECT, INSERT, UPDATE ON TABLE
    :"banking_schema".network, :"banking_schema".owners,
    :"banking_schema".receipts, :"banking_schema".engine_checkpoints
    TO trustchain_banking_runtime;
GRANT SELECT, INSERT, DELETE ON TABLE :"banking_schema".events TO trustchain_banking_runtime;
GRANT SELECT, INSERT ON TABLE :"banking_schema".payment_keys, :"banking_schema".archived_transactions
    TO trustchain_banking_runtime;
COMMIT;
