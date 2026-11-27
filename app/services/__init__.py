"""
Service layer: business logic shared by the HTTP API (app/api/) and the
desktop app (desktop/). Functions take a DB session plus typed arguments and
return Pydantic schemas or plain dicts — never ORM rows. Errors are
app.services.errors types, mapped to HTTP status codes in app/main.py.
"""
