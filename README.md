# Courses Platform: Backend

Django REST API, PostgreSQL, Redis and a background worker, all in Docker.
The website lives in its own project and only needs the address of this API.

## Run locally

You need Docker only.

    docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build

| What | Where |
|---|---|
| API | http://localhost:8090/api/v1/ |
| API documentation | http://localhost:8090/api/v1/docs/ |
| Every email the app sends | http://localhost:8025 |
| Django admin (read-only) | http://localhost:8090/platform-console/ |

Sample data is added on the first start. All accounts use the password `Demo-Pass-2026`:
`admin@example.com`, `teacher@example.com`, `student@example.com`.

Start again with an empty database: add `down -v` instead of `up -d --build`, then start it again.

## Tests

    docker compose -f docker-compose.test.yml run --rm --build tests

## Put it on a server

The server needs Docker and one file, `docker-compose.yml`. The code comes from a Docker image,
so **publish the image first**, from this folder:

    docker build --target production -t YOUR_NAME/courses_platform_api:latest .
    docker push YOUR_NAME/courses_platform_api:latest

If the server has an ARM processor, build with `docker buildx build --platform linux/arm64 ...`.
If the image is private, run `docker login` once on the server.

Copy `docker-compose.yml` to the server. Edit the settings in it, or put them in a file named
`.env` next to it:

    BACKEND_IMAGE=YOUR_NAME/courses_platform_api:latest
    FRONTEND_URL=https://www.example.com
    PUBLIC_API_URL=https://api.example.com
    API_DOMAIN=api.example.com
    TRUSTED_PROXY_COUNT=1
    ADMIN_EMAIL=you@example.com
    EMAIL_HOST=smtp.example.com
    EMAIL_HOST_USER=...
    EMAIL_HOST_PASSWORD=...
    DEFAULT_FROM_EMAIL=Courses Platform <no-reply@example.com>

Then:

    docker compose --profile https up -d

This creates the secrets, database, tables and first admin account, and gets an HTTPS certificate.
The domain must already point to the server, with ports 80 and 443 open.
Without a domain, or behind your own proxy, use `docker compose up -d`; the API listens on port 8090.

Read the generated admin password, then change it from the profile page:

    docker compose exec api cat /run/courses/admin_password

### Good to know

- **Email settings are required** for real use: sign-up codes, invitations and messages are emails.
- **Use the same parent domain** for the website and the API, such as `www.example.com` and
  `api.example.com`. Otherwise browsers block the sign-in cookie and people are signed out on every reload.
- `PUBLIC_API_URL` starting with `https://` turns on the HTTPS protections.
- `TRUSTED_PROXY_COUNT` is the number of proxies in front of the API. Keep it `0` when there is none.
- Visitors are limited to 200 requests per hour per IP. Raise `THROTTLE_ANON` if many share one IP.
- Uploaded files stay on the server. Set the `AWS_*` values to use S3-compatible storage instead.

### Update

    docker compose pull && docker compose up -d

Database changes are applied on start.

### Backups

The database is saved daily and kept for 7 days in the `backups` volume. Copy the saved files to another machine:

    docker compose cp backup:/backups ./backups

Uploaded files are not part of it; copy them with `docker compose cp api:/data/media ./media`.

Restore one. This replaces the current data:

    docker compose stop api worker
    docker compose exec backup bash -c 'PGPASSWORD=$(cat /run/courses/db_password) pg_restore -h db -U courses -d courses --clean --if-exists /backups/FILE.dump'
    docker compose start api worker

`docker compose down` keeps all data. `docker compose down -v` deletes it, backups included.
