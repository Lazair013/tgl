# TGL Expedition Backend

Backend service for managing expeditions with `chief` and `member` roles, expedition lifecycle rules, member invitations, JWT authentication, and WebSocket notifications.

## Stack

- Django 6
- Django REST Framework
- Simple JWT
- Channels + Daphne
- Redis channel layer
- SQLite by default

## Local Setup

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements-dev.txt
cd tgl
$env:DJANGO_SECRET_KEY="django-insecure-local-tgl"
$env:DJANGO_DEBUG="true"
$env:CHIEF_REGISTRATION_CODE="local-chief-code"
python manage.py migrate
daphne -b 127.0.0.1 -p 8000 tgl.asgi:application
```

WebSocket events require Redis at `redis://127.0.0.1:6379/0`. Use `REDIS_URL` to override it.

The API is available at `http://127.0.0.1:8000/api/`.

## Docker

```bash
docker compose up --build
```

The service starts at `http://127.0.0.1:8000/`.

Docker Compose starts Redis and stores the SQLite database in the `sqlite_data` volume. The Docker image installs only production dependencies from `requirements.txt`.

## Tests

```bash
cd tgl
$env:DJANGO_SECRET_KEY="django-insecure-local-tgl"
$env:DJANGO_DEBUG="true"
python manage.py test expeditions
```

## Authentication

Registration returns a JWT token pair:

```http
POST /api/auth/register/
Content-Type: application/json

{
  "email": "chief@example.com",
  "name": "Chief",
  "role": "chief",
  "chief_code": "local-chief-code",
  "password": "Ch1ef-route-password-42!"
}
```

Token endpoint:

```http
POST /api/auth/token/
Content-Type: application/json

{
  "email": "chief@example.com",
  "password": "Ch1ef-route-password-42!"
}
```

Use the access token for REST requests:

```http
Authorization: Bearer <access_token>
```

## REST API

```http
GET /api/users/me/
POST /api/expeditions/
GET /api/expeditions/
GET /api/expeditions/{id}/
POST /api/expeditions/{id}/invite/
POST /api/expeditions/{id}/confirm/
POST /api/expeditions/{id}/status/
```

`GET /api/expeditions/` is paginated with `page` query parameter support. The default page size is `50` and can be changed with `DRF_PAGE_SIZE`.

Only a `chief` can create an expedition. New expeditions always start as `draft`.

Create expedition example:

```json
{
  "title": "North route",
  "description": "Research trip",
  "start_at": "2026-05-03T12:00:00Z",
  "capacity": 5
}
```

Invite member example:

```json
{
  "user_id": 2
}
```

Change status example:

```json
{
  "status": "ready"
}
```

## Status Rules

Allowed transitions:

- `draft -> ready`
- `ready -> active`
- `active -> finished`

Before switching to `active`, the service validates that:

- `start_at <= now()`
- at least 2 members are confirmed
- confirmed member count does not exceed `capacity`
- no confirmed member is already in another active expedition

After `finished`, restarting the expedition or moving it back to `ready` is forbidden.

## Invitation Rules

- Only the expedition `chief` can invite members.
- Only users with the `member` role can be invited.
- The same member cannot be invited to the same expedition twice.
- Only invited members can confirm participation.
- Membership can move only from `invited` to `confirmed`.

## Concurrency

The `ready -> active` transition runs inside a transaction and locks rows in a deterministic order:

- the expedition row
- confirmed user rows ordered by `id`
- active member lock rows ordered by `user_id`

`ActiveExpeditionMember` has a one-to-one relation with `User`, so the database enforces that a member can belong to only one active expedition at a time. WebSocket notifications are sent through `transaction.on_commit`, so rolled-back transactions do not emit events.

## Static Files

`STATIC_ROOT` is configured as `tgl/staticfiles`, so `python manage.py collectstatic` can be used during image builds or deployment.

## WebSocket

Connection URL:

```text
ws://127.0.0.1:8000/ws/expeditions/?token=<access_token>
```

Events are delivered only to authenticated users and only for expeditions where the user is the `chief` or a member.

Event payload:

```json
{
  "event": "member_invited",
  "expedition_id": 1,
  "payload": {
    "member_id": 2
  }
}
```

Supported events:

- `member_invited`
- `member_confirmed`
- `expedition_status`
