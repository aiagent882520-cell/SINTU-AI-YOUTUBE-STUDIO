# SINTU Owner account recovery

Use this only on the SINTU host when the existing Owner username is known but the
password stored in the local Studio database no longer matches the operator's
intended password.

From the repository root:

```bash
python scripts/reset_owner_password.py
```

The script uses `SINTU_OWNER_USERNAME` (then the legacy
`SINTU_ADMIN_USERNAME`, then `admin`) to locate exactly one existing, active
Owner row. If the displayed login username differs, pass the exact existing
Owner username explicitly:

```bash
python scripts/reset_owner_password.py --username 'EXACT_OWNER_USERNAME'
```

It prompts for the new password twice without echoing it. Passwords must be at
least 12 characters. Before updating the single matched Owner row, it creates a
SQLite-consistent database backup in the same protected data directory with
file mode 600. It does not create accounts, change usernames, alter OTP/session
secrets, disable OTP, or touch other users. It fails closed if the database,
schema, or exact Owner row cannot be verified.

After a successful recovery, restart the SINTU API and sign in using the
existing Owner username, the new password, and the current six-digit
authenticator code. Never share the password, OTP, backup database, or
`.env` contents in chat or screenshots.
