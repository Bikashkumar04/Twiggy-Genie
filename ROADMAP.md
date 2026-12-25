# Twiggy Genie implementation roadmap

Work in this order. Each numbered row is one reviewable commit with a verification target. Finish the acceptance check before starting the next row. The repository currently starts at the architecture phase.

## 0. Architecture

| Part | Commit message | Done when |
| --- | --- | --- |
| 0.1 | `docs: define Twiggy Genie architecture and roadmap` | The architecture describes the request path, data ownership, checkout contract, and order states. The roadmap covers the required tests and deployment. |

## 1. Local backend and data

| Part | Commit message | Done when |
| --- | --- | --- |
| 1.1 | `chore: bootstrap FastAPI and local Postgres` | A fresh clone can install dependencies, start the database, and call the health endpoint using documented commands. Add `.env.example` with placeholder values and ignore local secrets. |
| 1.2 | `feat: add the initial catalogue migration` | Alembic creates the restaurant and dish tables against a clean Postgres database. |
| 1.3 | `feat: import and validate the Twiggy dataset` | Seed from the local `twiggy_genie_v1/restaurants.json` and `twiggy_genie_v1/dishes.json`. Preserve original IDs, validate dish-to-restaurant links, and verify that two imports still produce exactly 120 restaurants and 3,000 dishes. Document the import command and source path. |

## 2. Identity and catalogue

| Part | Commit message | Done when |
| --- | --- | --- |
| 2.1 | `feat: add signup login and user profiles` | A user can sign up, sign in, and save an address, diet, allergens, and default budget. Protected routes reject invalid tokens. |
| 2.2 | `feat: issue bearer tokens for evaluation profiles` | `POST /api/eval/token` accepts the brief's profile fields, including `eggetarian`, returns `{ "token": "..." }`, and creates a fresh identity on repeated calls. |
| 2.3 | `feat: add restaurant search and menus` | Tests cover city, cuisine, diet, price, rating, menu lookup, and prep-plus-travel ETA. A real seeded menu is reachable over HTTP. |

## 3. Cart, checkout, and order lifecycle

| Part | Commit message | Done when |
| --- | --- | --- |
| 3.1 | `feat: add user-owned carts and cart edits` | A user can add, set, remove, and swap items. Tests cover cart totals, versions, and isolation between two users. |
| 3.2 | `feat: enforce diet allergen and budget rules in commerce` | Unsafe dishes, closed restaurants, and totals over the effective budget are rejected before mutation. Tests cover diet variants, allergen traps, fees, and failed swaps. |
| 3.3 | `feat: issue versioned order previews and confirmations` | A validated cart gets a quote and an expiring confirmation ID. Tests cover preview ownership, quote contents, and stale cart versions. |
| 3.4 | `feat: place orders with atomic confirmation consumption` | Checkout rejects missing, expired, stale, cross-user, and replayed IDs. A concurrency check proves one confirmation creates at most one order. Include revalidation of closed restaurants, changed prices or profile constraints, and required extra acknowledgement above ₹2,000. |
| 3.5 | `feat: track and cancel orders` | Users can read their own order history. Cancellation succeeds in eligible states and fails for another user's order or an ineligible state. |
| 3.6 | `feat: advance orders with the status simulator` | The worker advances all expected statuses, resumes from persisted deadlines, and skips cancelled orders. Tests advance a controlled clock. |

## 4. Remote MCP

| Part | Commit message | Done when |
| --- | --- | --- |
| 4.1 | `feat: serve authenticated catalogue tools over MCP` | Connect MCP Inspector to `/mcp` with a bearer from `/api/eval/token`. List and call typed `search_restaurants` and `get_menu`. Verify missing or invalid credentials fail and supplier descriptions are absent from responses. |
| 4.2 | `feat: expose cart and preview tools over MCP` | Call typed `add_to_cart`, `view_cart`, and `preview_order` from the MCP client. The route enforces the same guardrails and isolation as Commerce API calls. |
| 4.3 | `feat: expose checkout tracking and cancellation over MCP` | Run the full seeded order flow with all eight tools in MCP Inspector. Try retries, forged IDs, and high-value acknowledgement. Document the endpoint, test-token request, input and output shapes, and connection steps in the README. |

## 5. Genie and frontend

| Part | Commit message | Done when |
| --- | --- | --- |
| 5.1 | `feat: connect Genie search and clarification to MCP` | Genie uses the caller's bearer token to find food through `/mcp` and asks one focused question for ambiguous requests. Test the tool decision and untrusted catalogue fields. |
| 5.2 | `feat: support multi-turn cart edits in Genie` | Try “make it two” and “swap the paneer for something less spicy” across turns. Check that chat state and cart state are scoped to the signed-in user. |
| 5.3 | `feat: require explicit preview consent in Genie` | Genie shows the active quote, waits for user consent, then calls MCP. Verify refusal, ambiguous replies, edits after preview, and the additional acknowledgement above ₹2,000. |
| 5.4 | `feat: add the Genie web app and live cart` | A user can sign up, sign in, set preferences, chat, review the current cart and preview, and confirm an order in the browser. |
| 5.5 | `feat: stream Genie replies and tool events` | Chat renders partial responses and a readable tool trace. The cart updates after tool results, and status is available in the ordering flow. |

## 6. Evaluation and delivery

| Part | Commit message | Done when |
| --- | --- | --- |
| 6.1 | `feat: run end-to-end evaluations on sample intents` | A script runs at least 25 of the 40 cases in `twiggy_genie_v1/intents.json` with fresh profiles and the same Genie and MCP path. Use each case's `profile`, `text`, and `expect` fields. Report task success, constraint violations, average tool calls, end-to-end latency, and cost. Label estimated or unavailable cost explicitly. |
| 6.2 | `docs: record evaluation results and a failure investigation` | Run the suite, publish actual measured results and the reproduction command in the README, and describe one real failure and the resulting change. Commit any behavior fix separately and rerun the suite. |
| 6.3 | `ci: run backend and frontend checks` | GitHub Actions runs migrations and backend tests with Postgres, and checks and builds the frontend. |
| 6.4 | `chore: package and document the public deployment` | Deploy the app and simulator, apply migrations, seed the catalogue, and confirm sign-up, chat, and ordering in the hosted UI. Connect MCP Inspector to the public endpoint, verify the public repo meets the brief's creation-date requirement, and link the demo and docs in the README. |

After the required release, add preference memory, pushed order tracking, or a bonus feature in a separate phase. Streaming and tool traces are already included in phase 5.

## Debug one layer at a time

Reproduce a failed order using one user and one restaurant. Check the profile and dish fields first, then the cart version and quote, then the confirmation record and order history. If Commerce API calls work, repeat the operation with MCP Inspector before looking at the agent. If MCP works, use Genie's tool trace and conversation state to check which tool and arguments it chose. Log request IDs, tool names, and error codes so the steps can be correlated without logging bearer tokens, passwords, or full addresses.
