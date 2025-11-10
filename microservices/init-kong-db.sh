#!/bin/bash
set -e

# Create Kong database
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" <<-EOSQL
    CREATE DATABASE kong;
    CREATE DATABASE konga;
    GRANT ALL PRIVILEGES ON DATABASE kong TO kong;
    GRANT ALL PRIVILEGES ON DATABASE konga TO kong;
EOSQL
