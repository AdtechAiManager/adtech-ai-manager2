# Auth testing playbook

Credentials: see /app/memory/test_credentials.md (single admin, no registration).

1. MongoDB: `db.users.find({role:"admin"})` -> password_hash starts with `$2b$`; unique index on users.email; index on login_attempts.identifier.
2. API:
```
curl -c cookies.txt -X POST $API/api/auth/login -H "Content-Type: application/json" -d '{"email":"all_business_12@outlook.it","password":"<see creds>"}'
curl -b cookies.txt $API/api/auth/me
```
Login returns user and sets httpOnly cookies access_token + refresh_token (SameSite=Lax, Secure).
3. All /api routes require login except: GET /api/, GET /api/sample-csv, GET /api/ebay/callback, POST /api/cron/sync-stock (Bearer secret), /api/auth/login|refresh|logout.
4. Brute force: 5 wrong passwords for same ip+email -> 429 for 15 min. Do NOT trigger this on the real admin email; use a fake email.
