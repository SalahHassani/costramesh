#!/bin/sh
# Make the secrets of a new installation. Run it once as root, in this folder or with a folder name.
# It never replaces a file: a new vault key could not open what the old one closed.
set -eu
folder=${1:-secrets}
program=10001 # the account in the container

if [ -e "$folder" ]; then
    echo "$folder exists already. Nothing was changed." >&2
    exit 1
fi
umask 077
mkdir "$folder"
password=$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')
printf '%s' "$password" >"$folder/database_password"
printf 'postgresql://mesh:%s@db/mesh' "$password" >"$folder/database_url"
head -c 32 /dev/urandom | base64 | tr -d '\n' >"$folder/vault_key"
chown "$program" "$folder/database_url" "$folder/vault_key"
chmod 400 "$folder"/*
mkdir -p backups
chown "$program" backups
chmod 700 backups
echo "Made $folder. Keep a copy of vault_key somewhere else than the backups."
