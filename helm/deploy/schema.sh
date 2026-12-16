#!/bin/sh
# 只允许在无网络、临时空卷中执行。整个生命周期只开 Unix socket。
set -eu
data=/var/lib/mysql
test -z "$(ls -A "$data")"
grep -q ' /var/lib/mysql tmpfs ' /proc/mounts
chown mysql:mysql "$data"
chmod 700 "$data"
mysqld --no-defaults --user=mysql --datadir="$data" --initialize-insecure
mysqld --no-defaults --user=mysql --datadir="$data" --socket="$data/demo.sock" \
    --pid-file="$data/demo.pid" --skip-networking --mysqlx=OFF --skip-log-bin &
pid=$!
cleanup() {
    kill -TERM "$pid" 2>/dev/null || true
    wait "$pid" || true
}
trap cleanup EXIT
trap 'exit 1' INT TERM
query() {
    mysql --no-defaults --protocol=socket --socket="$data/demo.sock" -u root \
        --default-character-set=utf8mb4 --batch --skip-column-names "$@"
}
attempt=0
until query -e 'SELECT 1' >/dev/null 2>&1; do
    kill -0 "$pid"
    attempt=$((attempt + 1))
    test "$attempt" -lt 90
    sleep 1
done
test "$(query -e 'SELECT VERSION() LIKE "8.4.%" AND @@innodb_page_size=16384')" = 1
query -e 'CREATE DATABASE helm_preview CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin'
for table_group in core quality platform; do
    query helm_preview < "/check/$table_group.sql"
done
counts=$(query -e "SELECT CONCAT(COUNT(*), '/', SUM(ENGINE='InnoDB')) FROM information_schema.tables WHERE table_schema='helm_preview'")
printf 'MySQL 8.4 012 baseline tables/InnoDB = %s\n' "$counts"
test "$counts" = "73/73"
# 保留 012 基线断言，再独立检查 013 的新增回执表。
query helm_preview < /check/013-guard.sql
counts=$(query -e "SELECT CONCAT(COUNT(*), '/', SUM(ENGINE='InnoDB')) FROM information_schema.tables WHERE table_schema='helm_preview'")
printf 'MySQL 8.4 013 tables/InnoDB = %s\n' "$counts"
test "$counts" = "75/75"
test "$(query -e "SELECT COUNT(*) FROM information_schema.referential_constraints WHERE constraint_schema='helm_preview' AND constraint_name IN ('fk_expired_session','fk_submission_library')")" = 2
query helm_preview < /check/014-operations.sql
counts=$(query -e "SELECT CONCAT(COUNT(*), '/', SUM(ENGINE='InnoDB')) FROM information_schema.tables WHERE table_schema='helm_preview'")
printf 'MySQL 8.4 014 tables/InnoDB = %s\n' "$counts"
test "$counts" = "81/81"
query helm_preview < /check/015-handoff.sql
counts=$(query -e "SELECT CONCAT(COUNT(*), '/', SUM(ENGINE='InnoDB')) FROM information_schema.tables WHERE table_schema='helm_preview'")
printf 'MySQL 8.4 015 tables/InnoDB = %s\n' "$counts"
test "$counts" = "82/82"
