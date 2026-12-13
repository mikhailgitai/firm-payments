# Firm payments

Run `docker compose up --build` and open [the API docs](http://localhost:8000/docs).
Set `API_PORT` in `.env` to change the host port.

PostgreSQL loads the schema and example firms on first startup.
Run `./test.sh` to build and test in a separate Compose project with its own database.

Send the example once against a fresh database.

```sh
curl -i -H 'Content-Type: application/json' --data-binary @examples/request.json http://localhost:8000/v1/payments/bulk
```
