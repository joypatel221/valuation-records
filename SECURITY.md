# Security

## Reporting a security problem

Please report it privately: on this repository's **Security** tab, choose **Report a vulnerability**.
Don't open a public issue for it, and don't include real client data. Use the demo data (`python -m app.seed`).

Only the latest version is maintained.

## Never put these in this repository

- Client reports, workbooks, deeds, photos or backups
- `vault.json`, databases, passwords or recovery keys
- `update-signing-key.pem`: with it, anyone could make an update the program would accept
