#!/bin/sh
# Make the secrets of a new installation. Run it once as root, in this folder or with a folder name.
# After an upgrade, run it again. It adds secrets that a new version needs.
# It never replaces a file: a new vault key could not open what the old one closed.
set -eu
folder=${1:-secrets}
program=10001 # the account in the container

umask 077
creation_code() {
    od -An -N18 -tx1 /dev/urandom | tr -d ' \n' >"$folder/creation_code"
    chown "$program" "$folder/creation_code"
    chmod 400 "$folder/creation_code"
}
audit_key() {
    head -c 32 /dev/urandom | base64 | tr -d '\n' >"$folder/audit_key"
    chown "$program" "$folder/audit_key"
    chmod 400 "$folder/audit_key"
    mkdir -p audit
    chown "$program" audit
    chmod 700 audit
}
if [ -e "$folder" ]; then
    if [ -e "$folder/creation_code" ] && [ -e "$folder/audit_key" ]; then
        echo "$folder exists already. Nothing was changed." >&2
        exit 1
    fi
    if [ ! -e "$folder/creation_code" ]; then
        creation_code
        echo "Added $folder/creation_code. Whoever creates a sandbox needs it."
    fi
    if [ ! -e "$folder/audit_key" ]; then
        audit_key
        echo "Added $folder/audit_key, which signs the audit records."
    fi
    exit 0
fi
mkdir "$folder"
password=$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')
printf '%s' "$password" >"$folder/database_password"
printf 'postgresql://mesh:%s@db/mesh' "$password" >"$folder/database_url"
head -c 32 /dev/urandom | base64 | tr -d '\n' >"$folder/vault_key"
chown "$program" "$folder/database_url" "$folder/vault_key"
chmod 400 "$folder"/*
creation_code
audit_key
mkdir -p backups
chown "$program" backups
chmod 700 backups
echo "Made $folder. Keep a copy of vault_key somewhere else than the backups."
echo "Whoever creates a sandbox needs the code in $folder/creation_code."
