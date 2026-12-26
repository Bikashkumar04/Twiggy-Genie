# Twiggy Genie

Twiggy Genie is a food ordering assistant backed by the Twiggy Commerce API. See the [architecture](ARCHITECTURE.md) and [implementation roadmap](ROADMAP.md).

## Run the backend locally

Install Python 3.12 or newer and Docker with Compose if using containerized PostgreSQL.

Run the commands from the repository root in PowerShell.

```powershell
Copy-Item .env.example .env
Add-Content .env ('AUTH_SECRET=' + (python -c 'import secrets; print(secrets.token_urlsafe(48))'))
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
```

These setup commands are intended for a fresh installation. Do not overwrite an existing configured `.env` file.

If using Docker for PostgreSQL:

```powershell
docker compose up -d --wait db
```

If using local PostgreSQL, configure the existing database connection in `.env`.

On macOS or Linux, use `cp` to copy `.env.example` and `.venv/bin/python` for the virtual environment commands.

Append a generated signing secret if one has not already been configured:

```bash
python -c 'import secrets; print("AUTH_SECRET=" + secrets.token_urlsafe(48))' >> .env
```

## Apply database migrations

With PostgreSQL running, apply the current schema from the repository root.

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

## Seed the local catalogue

Place `restaurants.json` and `dishes.json` from the supplied dataset in `twiggy_genie_v1/`, or pass their directory with `--dataset-dir`.

Apply the migrations first, then run the importer from the repository root.

```powershell
.\.venv\Scripts\python.exe -m scripts.import_catalogue
```

The v1 files import 120 restaurants and 3,000 dishes. Running the command again updates rows by their source IDs.

The importer preserves the `is_open` flags and allergen lists, stores prices in paise, and accepts spice level `0` because it appears in the v1 files.

## Start the backend

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload
```

## API documentation

- Swagger UI: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/health

The health endpoint returns `{"status":"ok"}` once the application can connect to PostgreSQL. A database connection failure returns HTTP 503.

The example settings use host port `5433` for Docker PostgreSQL. Local PostgreSQL typically uses port `5432`.

## Accounts and profiles

Apply the migrations before signing in. Open http://127.0.0.1:8000/docs to call the identity routes.

- `POST /api/auth/signup` takes an `email`, `password`, and `profile`. The profile contains `address`, `city`, `diet`, `allergens`, and `budget` in whole rupees. Address coordinates are optional and must be supplied as a pair.
- `POST /api/auth/login` takes an `email` and `password`. Both auth routes return a bearer token valid for one hour.
- `GET /api/profile` reads the signed-in user's profile.
- `PUT /api/profile` replaces it using the same fields as signup.

Include the token in the `Authorization: Bearer <token>` header for authenticated requests.

### Get a test bearer token

`POST /api/eval/token` creates a fresh user on each call. Supply a city, diet (`veg`, `jain`, `eggetarian`, or `nonveg`), an allergen list, and a budget in whole rupees.

```powershell
$testUser = Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8000/api/eval/token `
  -ContentType 'application/json' `
  -Body '{"diet":"eggetarian","allergens":["peanut"],"city":"Bengaluru","budget":500}'

Invoke-RestMethod -Uri http://127.0.0.1:8000/api/profile `
  -Headers @{ Authorization = "Bearer $($testUser.token)" }
```

### Search restaurants and menus

Use a bearer token with `GET /api/restaurants` or `GET /api/restaurants/{restaurant_id}/menu`.

Both endpoints accept:

- `query`
- `diet`
- `max_price` in rupees
- `max_eta_minutes`
- `min_spice`

Search additionally accepts:

- `cuisine`
- `min_rating`
- `limit`

Search uses one matching dish per open restaurant. Menu responses include the restaurant's open status and its matching dishes.

Prices in responses use `price_paise` and describe the dish before any order fees.

Both endpoints apply the signed-in user's city, diet, allergens, and default budget. A filter can narrow those preferences.

When a user's allergen falls outside the catalogue's supported labels, the search returns no matches.

The ETA is prep time plus estimated travel at 25 km/h over straight-line distance with a five-minute pickup buffer. Travel uses supplied address coordinates or the median of the city's restaurant coordinates.

## Run unit tests

Run the catalogue unit tests from the activated virtual environment:

```powershell
python -m unittest discover -s backend/tests
```

The unit tests require no database.

## Edit the cart

With a bearer token, `GET /api/cart` shows the current cart. Send `POST /api/cart/items` with `dish_id` and optional `quantity` to add a dish. Use `operation: "set"` with `quantity` to replace its quantity, `operation: "remove"` to delete the line, or `operation: "replace"` with `replacement_dish_id` to swap it. A swap without `quantity` keeps the old quantity.

The total includes a ₹30 delivery fee for a nonempty cart. The optional `max_total` field sets a cart budget in whole rupees. The profile budget still applies. The cart keeps its request budget until an edit supplies a new one or the cart is emptied. Failed edits leave the previous version and items intact.

## Preview, place, and track an order

Use the same bearer token and cart for each call.

1. Call `POST /api/orders/preview` to see the full quote and get a `confirmation_id` valid for five minutes. An edit to the cart requires a new preview.
2. After approving the quote, send `{"confirmation_id":"<id>"}` to `POST /api/orders`. For totals above ₹2,000, the first call returns `additional_confirmation_required` and a `challenge_id`. After approving a second time, send both IDs to the same endpoint. A successful order clears the cart.
3. Use `GET /api/orders/{order_id}` to see the order and status history. Use `POST /api/orders/{order_id}/cancel` while the status is `PLACED` or `ACCEPTED`.

### Run the order simulator

Apply migrations, then start the simulator from the repository root in a second terminal.

```powershell
.\.venv\Scripts\python.exe -m backend.app.simulator.worker
```

The simulator advances `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` in about 51 seconds using compressed demo timings. The quoted ETA still uses the catalogue's prep and travel estimates. Deadlines are saved in PostgreSQL so the simulator resumes after a restart. Add `--once` to process one batch and exit.

## Connect an MCP client

With the backend running and the database seeded, point a Streamable HTTP client at `http://127.0.0.1:8000/mcp`. Create a bearer token with the [test token request](#get-a-test-bearer-token) above. Use the same token throughout an order so all calls share the same cart. To try it in [MCP Inspector](https://github.com/modelcontextprotocol/inspector), run these commands in PowerShell after setting `$testUser`.

```powershell
$mcpUrl = 'http://127.0.0.1:8000/mcp'
$mcpAuth = "Authorization: Bearer $($testUser.token)"
npx --yes @modelcontextprotocol/inspector@2.13.0 --cli $mcpUrl --transport http --method tools/list --header $mcpAuth
npx --yes @modelcontextprotocol/inspector@2.13.0 --cli $mcpUrl --transport http --method tools/call --tool-name get_menu --tool-arg restaurant_id=R001 --header $mcpAuth
```

| Tool | Input and result |
| --- | --- |
| `search_restaurants` | Optional search filters. Returns `restaurants` with one matching dish per result. |
| `get_menu` | `restaurant_id` and optional menu filters. Returns `restaurant` and `dishes`. |
| `add_to_cart` | `dish_id` with optional `quantity`, `operation`, `replacement_dish_id`, and `max_total`. Returns the updated cart. |
| `view_cart` | No arguments. Returns the cart, version, totals, and ETA. |
| `preview_order` | No arguments. Returns `cart`, `confirmation_id`, `expires_at`, and `additional_confirmation_required`. |
| `place_order` | `confirmation_id` and, when required, `challenge_id`. Returns `status: "PLACED"` and an `order_id`, or `status: "additional_confirmation_required"` and a `challenge_id`. Obtain the user's additional approval before submitting that challenge. |
| `track_order` | `order_id`. Returns the order lines, status, and history. |
| `cancel_order` | `order_id`. Returns the updated order and history. |

Tool prices and totals use paise. Inputs such as `max_price` and `max_total` use whole rupees. Commerce failures are MCP tool errors with a code and message, such as `budget_exceeded` or `confirmation_stale`. Missing and invalid bearer credentials return HTTP 401.

For a remote deployment, use HTTPS and set `MCP_ALLOWED_HOSTS` to the hostname received by the backend. Comma-separated entries are added to the built-in loopback allowlist used by Genie. If a browser connects directly with an `Origin` header, list its exact trusted origins in `MCP_ALLOWED_ORIGINS`, also comma-separated.

## Run Genie in the browser

Set `GROQ_API_KEY` in the backend `.env`, install the updated Python requirements, apply migrations, and start the API. Genie uses `openai/gpt-oss-20b` on Groq by default. Set `GROQ_MODEL` to use a different Groq tool-calling model. If the API runs on a different port, set `GENIE_MCP_URL` to its `/mcp` URL.

In a separate PowerShell terminal, start the web app with Node.js 22.12 or newer.

```powershell
cd frontend
npm ci
npm run dev
```

Open the URL printed by Vite. Create an account, set delivery preferences, and try asking for a dish. The cart preview shows the full total. Select **Confirm** or say “yes” to place the displayed quote. For a high-value order, select **Confirm again** or type “confirm high-value order.”

Vite proxies `/api` to `http://127.0.0.1:8000` in development. Set `TWIGGY_DEV_API_URL` to override the proxy target. Build the frontend with `npm run build`. In production, serve the web app and proxy `/api` to FastAPI on the same origin.

`POST /api/genie/chat` returns a complete reply, conversation ID, tool trace, and token usage. The web app uses `POST /api/genie/chat/stream` for live tool activity, cart updates, and discovery replies. Keep proxy buffering disabled for this event-stream route.

## Discover restaurants

Genie fetches broad restaurant requests through MCP and displays verified menu items with delivery-inclusive totals and estimated delivery times. A restaurant can match through one eligible vegetarian dish even when its menu also serves meat. Ask for more options to continue the same search. When there are no exact results, Genie can offer alternatives at a different spice level or delivery time while keeping diet, allergen, and budget limits.

In **Preferences → Allergens**, use real ingredient names and leave the list empty only if you have no allergens to exclude. Older profiles with an unsupported label such as the API example `string` need a profile correction before Genie can verify dishes.

## Run the intent evaluations

With a seeded API running and Groq configured, run the first 25 supplied intents from the repository root. Keep the three JSON files in `twiggy_genie_v1/` or use `--dataset-dir`. [Assignment dataset archive](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip)

```powershell
.\.venv\Scripts\python.exe -m evals.run_intents --limit 25 --pace-seconds 10 --retry-wait 35 --input-usd-per-million 0.17 --output-usd-per-million 0.36 --report "$env:TEMP/twiggy-eval.json"
```

The runner issues a fresh token per intent, calls Genie’s JSON chat endpoint and its MCP tools, and checks the cart, preview, and any resulting order. It only approves orders for cases that expect a confirmation. `--case 1` reruns one intent. Latency includes within-case retries and excludes the pause between cases. Recommendation scoring requires a recognizable seeded dish name and uses the tool-returned dish IDs when available. Constraint violations reflect observable carts and orders. Prices in the command are USD per million tokens for `openai/gpt-oss-20b`. The estimate uses reported usage. [Groq pricing](https://console.groq.com/docs/models)

### Measured results

Both runs used cases 1–25, the v1 seed catalogue, and `openai/gpt-oss-20b` on Groq.

| Metric | Baseline | After the checkout fixes |
| --- | ---: | ---: |
| Successful cases | 6 / 25 (24%) | 9 / 25 (36%) |
| Observed constraint violations | 0 | 0 |
| Mean tool calls per case | 0.64 | 0.44 |
| Mean end-to-end latency | 8.46 s | 19.21 s |
| Reported input / output tokens | 41,778 / 9,181 | 33,602 / 2,300 |
| Estimated model cost | $0.010407 | $0.006540 |

Groq returned HTTP 429 for cases 20–25 in the rerun after the model reached its request quota. Those six cases count as unsuccessful, and retries contribute to the higher mean latency. The rerun also grades named recommendations using dish IDs observed through MCP where available. Case 5 expects a second confirmation above ₹2,000 while its supplied profile caps the order at ₹400. Genie applies the saved profile cap.

### Case 1 failure and fix

The baseline searched with a ₹300 dish limit and selected a ₹272 dish. The commerce service correctly rejected the ₹302 total after delivery. After the fee and spice filters narrowed the search to one valid match, the model described a preview in text without creating a cart. Genie now reserves ₹30 for delivery in discovery and can add the single verified match for an explicit flexible order. The rerun presented a real ₹122 quote with a 27-minute ETA and placed the order after approval. The fixes are `42fb1a2` and `b73cf58`.

## Deploy the web app, API, and simulator

The root `Dockerfile` builds React and bundles it with FastAPI. The same host serves the web app, `/api`, and `/mcp`. The same image runs the simulator with `python -m backend.app.simulator.worker`. Use an existing private PostgreSQL database through `DATABASE_URL` or the local `POSTGRES_*` variables.

The [Render Blueprint](render.yaml) provisions a Docker web service, a background worker, and private PostgreSQL in Singapore. It uses paid compute plans. In Render, create a Blueprint from the repository and supply `GROQ_API_KEY` in the web service's environment. Render generates `AUTH_SECRET`, shares the internal database connection with both services, and adds its assigned hostname to the MCP allowlist. Add a custom domain to `MCP_ALLOWED_HOSTS` if you use one. [Render Blueprint reference](https://render.com/docs/blueprint-spec)

Before the web service starts, `python -m scripts.seed_deployment` downloads the supplied v1 archive, verifies its checksum, applies migrations, and imports the restaurants and dishes. The simulator waits for the order schema during the initial rollout.

After deployment, verify `/health`, sign up and place a test order in the hosted UI, and watch the status advance. Use the deployed base URL for the [MCP Inspector steps](#connect-an-mcp-client) and the evaluation runner.
