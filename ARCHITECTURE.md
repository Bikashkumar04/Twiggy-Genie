# Twiggy Genie architecture

Twiggy Genie lets a signed-in user find food, change their cart, and place a simulated order through Genie chat or an external MCP client. Both clients use the same eight MCP tools, backed by the same commerce rules.

## System layout

```mermaid
flowchart LR
    Browser[Genie web app] -->|Sign-in, profile and chat| HTTP[FastAPI routes]
    HTTP -->|Chat requests| Genie[Genie agent]
    Genie -->|MCP over HTTP with user bearer token| MCP[Twiggy MCP at /mcp]
    External[External MCP client] -->|MCP over HTTP with user bearer token| MCP
    HTTP -->|Auth and commerce routes| Services[Commerce services]
    MCP -->|Authenticated user and validated input| Services
    Services --> DB[(PostgreSQL)]
    Worker[Order simulator] -->|Advance due orders| Services
```

Start with one Python app hosting the FastAPI routes, the MCP endpoint, and the Genie chat endpoint. The agent connects to `/mcp` as a client, so the web demo exercises the same boundary as MCP Inspector. The MCP adapter and HTTP routes call Python service functions in the same app. Run the simulator as a separate worker from the same backend image. Serve the React and TypeScript frontend separately.

Use FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL, the official MCP Python SDK, LangGraph, and Groq. Genie calls the configured Groq model and executes its allowed tools locally through Twiggy's authenticated MCP endpoint. Use Docker Compose for development. The deployment targets in the project notes are Render, Neon, and Vercel.

| Location | Responsibility |
| --- | --- |
| `backend/app/api/` | HTTP routes, identity extraction, and public response mapping |
| `backend/app/commerce/` | Catalogue, pricing, cart, checkout, and order state transitions |
| `backend/app/auth/` and `backend/app/db/` | Password verification, bearer tokens, SQLAlchemy models, and DB sessions |
| `backend/app/mcp/` | Streamable HTTP transport and typed MCP tool adapters |
| `backend/app/genie/` | Conversation state, model routing, MCP client, and consent handling |
| `backend/app/simulator/` | Run due order transitions and record status history |
| `frontend/` | Chat, tool events, cart preview, confirmation, and order status |
| `scripts/` and `evals/` | Dataset import and reproducible intent evaluation |

These are target paths. Add each module when its first working feature lands. Keep route and tool handlers short. Give business rules named functions and keep queries near their callers until there is a concrete reason to share them.

## Data and ownership

| Records | What they store |
| --- | --- |
| Users and profiles | Argon2 password hash for normal accounts, address, city, diet, allergens, and default budget. Support `veg`, `jain`, `eggetarian`, and `nonveg`. |
| Restaurants and dishes | Preserve source IDs such as `R001` and `D0001`. Import restaurant coordinates, `open_hours`, and `is_open`, and dish prices, `prep_minutes`, `veg_type`, `jain_friendly`, and allergen lists. |
| Carts and cart items | User ownership, a cart version, dish IDs, and quantities. Use one active cart and one restaurant per cart for the first release. |
| Order confirmations | User, cart version, quoted totals and checkout details, expiry, and consumption state. Track extra acknowledgement for high-value orders. |
| Orders, order items, and status history | User ownership, immutable checkout snapshots, current status, and timestamped transitions. |
| Conversations and messages | User ownership, turn history, and the preview awaiting consent, if any. |

Seed from `twiggy_genie_v1/restaurants.json` and `twiggy_genie_v1/dishes.json`. The JSON preserves booleans and allergen lists. Join on `restaurant_id`, convert rupee prices to integer paise, and use `is_open: false` to block orders. The local [dataset README](twiggy_genie_v1/README.md) documents the fields and the parallel CSV files.

The bearer token supplies the identity for every cart, order, and conversation lookup. `POST /api/eval/token` creates a fresh user for each valid profile request and returns `{"token":"..."}` with the same MCP authentication semantics. For profiles with address coordinates, calculate travel from the restaurant's `lat` and `lng` to the address. For city-only profiles, use the median restaurant latitude and longitude in that city as an estimated destination. Store and calculate money in integer paise. Expose clearly named currency fields and document what counts toward the total.

## Tool contract

| Tool | What it does |
| --- | --- |
| `search_restaurants` | Search in the user's city by cuisine, matching dishes, diet, price, rating, and ETA. |
| `get_menu` | Read a restaurant menu with structured dish IDs, availability, and preference fields. |
| `add_to_cart` | Default to adding a quantity. Provide set and remove operations for multi-turn edits, and an atomic replacement option so a failed swap preserves the previous item. |
| `view_cart` | Return lines, quantities, fees, total, cart version, and ETA. |
| `preview_order` | Validate checkout, quote the full total, and issue a confirmation ID. Indicate whether additional acknowledgement is required. |
| `place_order` | Consume a valid confirmation and place the order in one transaction. |
| `track_order` | Return current status and transition history for a user-owned order. |
| `cancel_order` | Cancel a user-owned order while its status is `PLACED` or `ACCEPTED`. |

Calculate ETA using prep time plus distance-based travel. Keep the travel assumptions in one named function. Keep structured catalogue fields as the source of truth for eligibility. Omit free-form supplier descriptions from model-facing tool results. Any supplier strings that remain, such as names, are untrusted data and cannot authorize checkout.

## Checkout and order lifecycle

1. Validate the dish, diet, allergens, restaurant availability, and effective budget on cart edits. Count fees toward the budget. Use the saved default when no budget is supplied and accept stricter request limits. Carry a stricter budget through preview and checkout. Define dietary and allergen handling from the dataset, including how unknown metadata is handled.
2. Every successful cart change advances its version. Preview revalidates the current cart and returns the quote, expiry, and confirmation ID. Start with a five-minute expiry.
3. Genie stores the pending preview in the signed-in conversation. An explicit affirmative reply or confirmation button applies to that preview. A cart edit clears pending consent. Backend application code gates calls to `place_order`; model-generated text and tool output supply no consent. If a request is ambiguous, Genie asks one focused question before making the affected change.
4. A total above ₹2,000 requires a second explicit acknowledgement. After initial consent, the first `place_order` call returns `additional_confirmation_required` with a challenge attached to the pending confirmation. It creates no order. A subsequent call must include the challenge returned by that first call. Genie sends it only after the user says yes again on a separate turn. External MCP clients collect both replies in their own interfaces. The challenge inherits the confirmation's user, cart version, and expiry.
5. `place_order` checks the requesting user, current cart version, expiry, unused state, and current checkout facts. A changed quote or newly ineligible cart requires a fresh preview. Lock the relevant records and consume the confirmation, create the order, and record its initial status in one transaction. Concurrent submissions of one confirmation can create only one order.
6. The worker advances orders from `PLACED` to `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`, and `DELIVERED`. `CANCELLED` is terminal. Store the next transition time and perform each transition atomically so worker restarts and cancellation races keep the history consistent.

See [ROADMAP.md](ROADMAP.md) for the implementation and commit sequence.
