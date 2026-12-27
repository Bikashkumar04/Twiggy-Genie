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

- `POST /api/auth/signup` takes an `email`, `password`, and optional `profile`. The UI asks for the delivery address after account creation. The profile contains `address`, `city`, `diet`, `allergens`, and `budget` in whole rupees. Address coordinates are optional and must be supplied as a pair.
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

Both endpoints apply the signed-in user's city, diet, allergens, and default budget. `use_saved_budget=false` enables browsing across price ranges. An explicit `max_price` still limits the price per dish.

Genie restaurant cards include the count and starting price of matching dishes, plus distance when address coordinates are available. `GET /api/genie/restaurants/{restaurant_id}/menu` and `POST /api/genie/cart/items` use authenticated MCP tools and accept a conversation ID to apply its constraints. Broad restaurant discovery can show compatible restaurants at any price. The cart applies the active meal budget or the saved default and includes the delivery charge. The current pricing model has no separate tax line.

When a user's allergen falls outside the catalogue's supported labels, the search returns no matches.

The ETA is preparation plus straight-line travel and a pickup buffer. For a cart from one restaurant, preparation is the longest dish prep time, assuming the kitchen prepares dishes in parallel. Travel uses Haversine distance from confirmed coordinates or the city median when coordinates are unavailable. Set `DELIVERY_SPEED_KPH` (default 25) and `DELIVERY_PICKUP_MINUTES` (default 5) to change the assumptions. Active order cards show the simulator's remaining time alongside the original quote ETA.

Set `GEOCODER_BASE_URL` to an authorized private Nominatim-compatible service to enable GPS address lookup and optional manual address geocoding. The authenticated endpoints call its `/reverse` and `/search` paths. Browser GPS needs HTTPS or localhost and user permission. Manual delivery addresses work without a geocoder.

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
3. Use `GET /api/orders/{order_id}` to see the order snapshot and full status history. Use `GET /api/orders?status=all&limit=20&offset=0` to list your orders newest first. History supports `active`, `delivered`, and `cancelled` filters.
4. The web app polls `POST /api/orders/track` with an `order_ids` array while tracked orders are active. It stops polling each order after delivery or cancellation.
5. While an order is `PLACED` or `ACCEPTED`, send `{"confirmed":true,"reason":"Optional reason"}` to `POST /api/orders/{order_id}/cancel`. Use `POST /api/orders/{order_id}/reorder` with `{}` to add eligible items from an ended order at current prices. Reorder returns the items added or skipped and the old and current unit prices.

### Run the order simulator

Apply migrations, then start FastAPI. It runs the simulator by default. Set `ORDER_SIMULATOR_IN_API=false` if you run the separate worker.

```powershell
.\.venv\Scripts\python.exe -m backend.app.simulator.worker
```

The simulator advances `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` in about 51 seconds using the existing demo timings. The quoted ETA still uses the catalogue's prep and travel estimates. Deadlines and status timestamps are saved in PostgreSQL, and overdue stages catch up on restart. Add `--once` to the separate worker to process one batch and exit.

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
| `cancel_order` | `order_id` and optional `reason`. Returns the updated order and history. |
| `list_orders` | Optional `status`, `limit`, and `offset`. Returns the signed-in user's order history. |
| `reorder_items` | `order_id` and optional cart `constraints`. Returns the updated cart and a report of prices and eligibility. |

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

### Conversation history

Apply migration `0010` with `python -m alembic upgrade head`. It adds transcript storage and backfills the user and assistant messages that the previous implementation still retained. Legacy timestamps reflect the migration time. New messages keep their original timestamps and interactive cards.

Open **Chats** to create, search, rename, delete, and reopen conversations. **Select dish** stores a verified reference for follow-up questions. Each conversation supplies LangGraph with bounded recent context, saved constraints, and relevant history snippets when requested. The cart and orders belong to the account.

- `GET /api/genie/conversations?q=&offset=0&limit=30` lists or searches owned conversations.
- `GET /api/genie/conversations/{id}` restores the latest messages, selection, and any valid approval. Use the returned `before` cursor to load older messages.
- `PATCH /api/genie/conversations/{id}` takes `{"title":"Dinner plans"}`. `DELETE` on the same path removes the conversation and transcript.
- `PUT /api/genie/conversations/{id}/selection` validates a `restaurant_id`, `dish_id`, and `quantity` against the current menu.

Run `node frontend/tests/conversation-smoke.mjs` with a local Chromium debugger to check the sidebar and browser restoration. Run `python -m backend.tests.conversation_recovery_smoke` to check PostgreSQL persistence across backend restarts.

With Groq configured, run `python -m backend.tests.conversation_live_smoke` for English, Hinglish, delivery estimates, and selected-dish follow-ups. Run `python -m evals.run_intents --limit 25` for the supplied intent benchmark.

Genie applies a LangGraph intent and scope check before handling chat requests. Greetings, application help, and out-of-scope redirects use no MCP tools. Mixed requests use the exact food-related excerpts and run read-only. The existing checkout button validates its confirmation ID and approval stage independently. If the language service cannot classify a chat message, the turn stops before tools run. Direct menu, cart, and order controls retain their existing validation.

Run `python -m backend.tests.genie_scope_live_smoke --api http://127.0.0.1:8000` to verify the scope gate with Groq and the seeded catalogue.

The browser smoke test uses Node 22 or newer and a local Chromium browser with remote debugging enabled on port 9222. With the backend and frontend running, set `TWIGGY_TEST_URL` to the frontend URL and run `node frontend/tests/menu-smoke.mjs` from the repository root. It creates test accounts and carts and exercises location, menu selection, and checkout preview. `TWIGGY_CHROME_URL` overrides the browser debugging URL.

Run `node frontend/tests/orders-smoke.mjs` with the simulator running to verify checkout, tracking through delivery, history after refresh and sign-in, cancellation, and reorder. Run `python -m backend.tests.order_recovery_smoke` against local seeded PostgreSQL with other simulators stopped to verify restart recovery and price changes. Both tests create fixture orders.

`POST /api/genie/chat` returns a complete reply, conversation ID, tool trace, and token usage. The web app uses `POST /api/genie/chat/stream` for live tool activity, cart updates, and discovery replies. Keep proxy buffering disabled for this event-stream route.

### Temporary dietary orders

Genie starts each chat with the saved profile diet. If a request conflicts with that diet, Genie asks who the order is for. Explicit guest requests can search immediately. Once confirmed, the temporary diet is stored in that conversation and applies to its recommendations, menus, cart, and checkout. Use **Use my saved preferences** to exit the temporary mode.

Saved allergens and delivery details still apply, along with any applicable budget and delivery limits. For a two-recipient request, Genie splits the combined budget equally, including delivery for each group. Choose from one group and finish that checkout before ordering from the other.

Migration `0011` adds a nullable dietary authorization field to carts. Apply it with `python -m alembic upgrade head` before running the updated API and MCP server. Use the same application authentication configuration for both deployments.

Run the dietary integration smoke test with `python -m backend.tests.dietary_order_smoke` against a migrated local PostgreSQL catalogue. The default run supplies controlled classifier responses. Pass `--live` to use the configured Groq service.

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

The root `Dockerfile` builds React and bundles it with FastAPI. One Render web service serves the web app, `/api`, and authenticated Streamable HTTP MCP at `/mcp`. The order simulator runs inside FastAPI. PostgreSQL on Neon stores accounts, conversations, carts, orders, and the catalogue.

1. Push the repository branch containing the [Render Blueprint](render.yaml) and the two tracked catalogue JSON files.
2. In the Render Dashboard, choose **New → Blueprint**, connect the repository, and select that branch. Leave the Blueprint path as `render.yaml`. The plan creates one **Free** Docker web service in Singapore. [Render Blueprint guide](https://render.com/docs/infrastructure-as-code)
3. Set `DATABASE_URL` to your direct Neon PostgreSQL connection string, including its TLS parameters. Set `GROQ_API_KEY` to your Groq key. Enter both values in Render. Render generates `AUTH_SECRET`.
4. Deploy. The container uses Render's `PORT` for both the HTTP listener and Genie's internal MCP connection. Before serving traffic it applies Alembic migrations and inserts any missing entries from the bundled catalogue of 120 restaurants and 3,000 dishes. Later restarts preserve existing rows.
5. Open the assigned HTTPS URL and check that `/health` returns `{"status":"ok"}`. Sign up, ask Genie for a meal, and place a simulated order. For an external MCP client, use the hosted `/mcp` URL and a Twiggy bearer token. Add a custom hostname to `MCP_ALLOWED_HOSTS` if you use one, and its HTTPS origin to `MCP_ALLOWED_ORIGINS` if a browser client needs it.

Render Free services sleep after 15 minutes without inbound traffic. The simulator resumes on wake-up and applies overdue order transitions using timestamps stored in Neon. [Render Free limits](https://render.com/docs/free)

To test the deployment locally, build the image with `docker build -t twiggy-genie:render-free-local .`, make the `postgres:16` image available, then run `python -m backend.tests.render_free_smoke`. The smoke test creates a disposable local database.
