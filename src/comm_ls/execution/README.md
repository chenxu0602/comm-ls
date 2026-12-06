# Execution phase 1: local offline safety preview

## Operator goals for automation

1. Prevent manual order-entry errors. Derive whole-share quantity from the
   reviewed account target, current inventory and outstanding orders, never
   from a broker UI default. Verify the exact account, instrument, direction
   and share count again at the broker boundary. An intended one-share order
   becoming 100 shares is a hard rejection, not a warning or a request for
   large-order approval. See the
   [2026-11-17 SPY incident](../../../docs/ib_spy_order_incident_2026-11-17.md).
2. Make execution easier to control with less manual supervision. Keep
   account workflows separate; show what is held, working, filled or left
   and why. Wait for usable quotes, avoid duplicate sends, and preserve clear
   pause and manual handoff. Judge changes on operator control and visibility,
   not on how quickly or how many orders fill.

## Restricted real broker lifecycle probe (phase1e, explicit opt-in only)

TWS support: use `prepare-crypto-test --symbol COIN --port 7496` with Gateway
closed. Preparation remains read-only. The new draft includes `broker_port` in
its digest. Submit/recovery infer that pinned port; an explicit `--port 7496`
must match, or the CLI fails BEFORE connecting. Allowed localhost pilot ports
are Gateway4001 and TWS7496 only; a port alone never proves account identity.
Existing journal rows migrate additively as4001 with IDs/states preserved.
Recovery cannot silently move an old Gateway attempt to the TWS endpoint.
No automatic migration/retry of orders or changed draft contents is authorized.

For intermittent quote failures use the same-path READ-ONLY diagnostic, even
with an expired recorded draft (it never authorizes, submits or cancels):
`check-crypto-test --port 7496 --intent-id <recorded-draft-id>`.
It reports current preflight only, never establishes the past failure's cause
or extends draft validity. Quote errors include sides/sizes/receipt timestamps,
data type/spread/min tick, reason codes and API messages. Initial streaming
readiness is awaited up to8seconds, then quotes are checked again after fresh
inventory/order requests. No weakened spread/size/freshness checks or price
fallback. Development read-only reproduction onNov18 observed all quote fields
missing, followed by a later same-path pass; intermittent initial data readiness
is a hypothesis, not proof of the previous user attempts' exact cause.
Preparation now uses the same8second bounded readiness approach instead of its
old fixed5second sleep; inspection's ordinary observation duration is unchanged.
No auto-reconnect, repeated subscription retries or live-order retries were added.

The separate `live_probe.py` adapter and CLI implement ONE Crypto BUY1 cover
followed by a bounded cancellation attempt. On2026-11-18, the TWS probe's local
client reported `ApiCancelled` and its same-connection verification incorrectly
returned no open order. A later independent read-only client found the exact
COIN BUY1 LMT115.64 order still `Submitted`; the operator manually cancelled it.
A subsequent independent snapshot showed no open order, zero executions and
position-3. Cancellation verification has since been hardened and regression
tested. Main submission and daily target execution remain disabled. This is not
a daemon or a general broker adapter, and passing tests does not validate the
full executor.

Keep Gateway Read-Only during preparation. First pause Crypto and generate a
NEW draft (previous examples have expired):

```bash
uv run python -m comm_ls.execution pause --book crypto
uv run python -m comm_ls.execution prepare-crypto-test --symbol COIN
```

After inspecting that exact account/contract/BUY1/limit, the operator may
explicitly uncheck Gateway Read-Only and invoke the following opt-in command
within the draft's two-minute validity. Replace ALL placeholders from that same
fresh draft. Do not run this template blindly or reuse an old price/hash.

```text
uv run python -m comm_ls.execution submit-crypto-test \
  --intent-id <fresh-payload.intent_id> --digest <fresh-digest> \
  --confirm "LIVE U21101183 BUY 1 COIN LIMIT <fresh-payload.limit_price>" \
  --accept-fill-risk --exclusive-account-control
```

The acknowledgements accept that the order CAN fill and attest no concurrent
manual/bot trading on Crypto. Pause remains on: this explicit test is the ONLY
exception. Pinned localhost4001 or7496/client75, existing COIN/MSTR short only, BUY1 LMT
DAY/outsideRth=false. Before sending, fresh same-connection position/orders/quotes
must agree, with valid broker liquid-hours calendar, outside RTH and at least
15minutes before next regular open. The exact approved limit must remain inside
the fresh bid*0.99 to ask*1.0025 collar and latest tick; no automatic repricing.
Never assume an outside-RTH order cannot remain until the open.

The order ID/ref/approval digest are persisted BEFORE transmission. A used intent
cannot be sent again, even after a verified cancellation. Any unresolved probe
blocks another probe for this account in the SAME local database. Use one private
canonical journal; changing/deleting the DB defeats that local safeguard.
This is not a broker-enforced idempotency key or cross-host lock.

After submission the probe waits at most3seconds for initial status, attempts to
cancel its exact unchanged owned order if not terminal, then waits at most8seconds
for terminal status. Each broker request also has an8second timeout. Cancellation
is verified on a separate READ-ONLY client against two successive account-wide
open-order snapshots, executions and positions. `ApiCancelled` on the sending
client's local Trade object is only a pending signal, never success by itself;
a still-visible order or inconsistent snapshot becomes `UNKNOWN`. A cancel
request or disconnect alone is never success. Changes to the order's quantity,
price or identity prohibit automatic cancellation. Unknown transmission, timeout,
or inconsistent evidence is UNKNOWN, never automatic retry or flatten.

Recovery uses recorded IDs and NEVER places/replaces an order:

```text
uv run python -m comm_ls.execution recover-crypto-test --intent-id <recorded-id>
uv run python -m comm_ls.execution recover-crypto-test --intent-id <recorded-id> --cancel
```

The first is read-only; the second can cancel only the exact owned unchanged
probe and needs Gateway write permission. Broker visibility/history is limited;
an unresolved old probe may require operator investigation. Do not clear the
journal to bypass UNKNOWN. Ctrl-C/SIGKILL cannot guarantee cancellation. If any
outcome is unclear, inspect Gateway Orders/Trades immediately and resolve the
residual order manually. After confirmed completion, restore Gateway Read-Only;
reconcile any real fill into inventory/hedges and the daily IB statement.

## Restricted live-test draft gate (phase1d, STILL NO SUBMISSION)

```bash
uv run python -m comm_ls.execution prepare-crypto-test --symbol COIN
```

Keep Gateway Read-Only. This command connects READ-ONLY, fetches current Crypto
inventory/API-visible working orders/live bid/ask/minimum tick and produces a
short-lived `DRAFT_NOT_APPROVED` candidate. It does not submit any broker order.
Initial scope is only COIN or MSTR BUY1 to cover an existing short in U21101183.
No main-account test, ETF, new short or new long is permitted. Require zero
API-visible working orders on Crypto and fresh usable quotes. Candidate limit
is at bid rounded down to the broker minimum tick, at mostUSD1000, DAY/RTH-only.
This is a smoke-test candidate, not a daily targets order or an alpha suggestion.
If it eventually fills, that manual-test fill must enter actual inventory/hedges.

The draft's hash binds exact account/contract/action/quantity/limit and baseline
position. Local event log stores it as NOT APPROVED. Two-minute expiry only
invalidates the draft; it is NOT a broker order expiry or cancellation guarantee.
The separate phase1e write-side preflight refreshes positions/orders/quotes and requires
explicit fill-risk and exclusive-account-control acknowledgements, persistent
broker IDs, exact-size checks and cancellation/recovery verification. A draft
hash is not a signed user approval. Only the explicit phase1e CLI can submit.
Do not uncheck Read-Only merely because preparation or local simulation passed.

Actual read-only validation on2026-11-18 succeeded: COIN position-3, candidate
BUY1 at116.26 against bid116.26/ask116.60. That historical draft is EXPIRED, not
an order to execute. The later one-share lifecycle test is recorded above.

## Local account-isolated order lifecycle laboratory (phase1c)

```bash
uv run python -m comm_ls.execution simulate-orders
uv run python -m comm_ls.execution simulate-orders --book main
```

This command NEVER connects to IB. It exercises a durable local simulated broker
using `SIM_CRYPTO` (default) or `SIM_MAIN` (`--book main`), never an IB account.
All fills/prices are synthetic test injections (COIN100/BHP100 are NOT proposed quotes).
Output explicitly says `ib_connected=false`, `can_submit_to_ib=false`. It does
not execute the daily targets and does not evaluate profitability.

Scenarios: submit/cancel, partial fill then cancel remaining, fill during cancel,
lost send acknowledgement and restart reconciliation without resubmission, and
rejection of quantity100 when approved2. Tests also cover expiry/price/hash binding,
default simulation pause, >USD1000 explicit confirmation, duplicate execution IDs,
concurrent active same-symbol intents, manual broker-price changes (pause/review,
never overwrite), lost cancellation acknowledgement and ambiguous send outcomes.

Orders are DAY LIMIT only, RTH flag fixed false for outsideRth; no MKT fallback.
Intent is durably reserved BEFORE simulated send. Unknown outcome prevents retry;
cancel request does not mean cancelled, and fill races preserve actual simulated
fills. Local state `.execution-local/sim-orders.sqlite3` is ignored by Git and is
separate from broker observation/preview state. Simulated account pause and active
same-symbol order constraints are isolated by account. Existing Crypto-only
journals migrate without deleting orders/events; Main starts paused. Do not remove
the old database to upgrade. Simulation-only pause is restored
at the end of scenarios; no main/Crypto real-preview pause flag is changed.

This is NOT a live-ready generic broker engine: it only accepts the exact local
SimulatedBroker class and matching SIM_CRYPTO/SIM_MAIN scope, with no IB submit/cancel adapter. It
does not yet implement exchange calendars, authenticated package approvals,
target/position/working-order pretrade reconciliation, real shortability/margin,
complete crash/bust/correction semantics, aggregate parent budgets or live hedge
controls. The separate preview policy must not be bypassed by wiring this lab to
IB. The lab cannot enable either real account's sending. Keep Gateway read-only
except during a separately approved phase1e probe.
IB paper vs live test selection and exact live test parameters need operator
confirmation before any real broker order test. Never assume closed market means
an order cannot eventually execute. For IB testing, cancellation must be verified
and residual orders/fills reconciled, not simply disconnect-and-assume-cancelled.

This is NOT a trading daemon yet. Daily package preview and bounded READ-ONLY IB
observation cannot submit/cancel. The isolated opt-in phase1e probe is the only
real write path; no pricing algorithm, daemon, Git pull or daily-package sending
is implemented. No command changes production strategy configuration or targets.

## Read-only live target reconciliation (`preview-ib`)

The next runtime building blocks are isolated in `approval.py` and `monitor.py`
but are NOT wired to live daily-order submission yet. Large-order approval is
bound to the exact package digest, account, side, whole-share quantity, limit
and notional; amounts above USD1,000 require an explicit macOS Approve dialog,
and no GUI/timeout denies. The monitor core treats manual limit-price edits as
operator-owned, but quantity or identity edits require an account pause. Its
intraday PnL primitive marks opening inventory from previous close, applies
today's fills, separates realized/unrealized gross and marks net PnL unknown
until IB commission data arrive. These functions are locally unit-tested only;
event subscriptions, durable fill reconstruction, order writes and the hedge
controller remain to be integrated and tested before real daily execution.

`preview-ib` joins one exact-date formal package to a fresh localhost IB
snapshot. It always connects with IB API `readonly=True`; it has no place/cancel
path. It reads the selected account's positions, API-visible open orders and
fresh quotes, logs the raw observation locally, and runs the same threshold,
manual-only, $500 warning, $1,000 confirmation and stock-before-hedge ordering
rules as the offline planner. A missing/unusable quote blocks that stock row.
Hedges remain deferred until actual post-stock-fill inventory is reconciled.
API visibility is not atomic or complete; inspect TWS manually and reconcile the
daily activity statement. This is a validation aid, not trade permission.

For tonight's 2026-11-18 packages, while TWS is open and API Read-Only remains
enabled:

```bash
uv run python -m comm_ls.execution resume --book all
uv run python -m comm_ls.execution preview-ib --book main \
  --package targets/2026-11-18 --date 2026-11-18 \
  --port 7496 --client-id 73 --brief
uv run python -m comm_ls.execution preview-ib --book crypto \
  --package targets-crypto/2026-11-18 --date 2026-11-18 \
  --port 7496 --client-id 73 --brief
uv run python -m comm_ls.execution pause --book all
```

`resume` only removes the local preview pause; it never changes IB permissions.
Omit `--session-open` before the regular session begins (stock rows remain
`WAIT_OPEN`). Only add it after independently confirming that the relevant US
regular session is open; it is an operator assertion, not exchange-calendar
validation. Repeat the read-only preview after any material fill/manual action
to refresh inventory and working-order netting. Do not manually submit preview
rows as a batch: $1,000+ rows need separate human review, quotes can change, and
there is not yet an approved order-placement/reprice/cancel/hedging controller.

For a continuous dry run add `--watch 3` and omit `--session-open`.
This holds a single read-only IB connection and quote subscription set,
repeats account observation and reports each actionable difference and quote
blocker. It simulates the session gate to preview the plan even before the
open; it does not detect exchange open, reconnect automatically, or send
orders. Indicative passive limits are at the bid for buys or ask for sells
on a validated, unlocked quote, subject to planner gates. Start simultaneous
book watches with different client IDs and stop them with Ctrl+C.
The watch table colors statuses automatically on interactive terminals. Use
`--color never` for plain logs or `--color always` to force colors. `REF USD`
is the planner's reference notional, not shares times the passive limit.

### Explicit live stock pilot

`run-daily-stocks` arms one formal package per account, scans nonzero stock
children and automatically uses the same live submission path for each eligible
name, largest reference notional first among currently ready names. Start one
process per book, with exact confirmation `LIVE ACCOUNT YYYY-MM-DD ALL STOCKS`.
It can wait before the open with one quote observation connection and retries
pre-send quote failures through the regular trading day. It checks IB liquid
hours for each send, so an early close blocks further sends even if the
observer is still running. An uncertain broker send stops the queue and pauses
the book.
It reports API-visible working/fill counts during the window and pauses on
observed quantity or side changes to accepted orders from the current process.
No hedge, PnL, automatic end-of-window cancellation or after-window monitoring
is implemented here.
The live runner highlights `SEND`, `IB ACK`, and individual owned `FILL`
events. Fill lines use IB execution IDs and are deduplicated within a process;
the execution count includes all API-visible executions for the account.
The queue table prints on state changes, with a compact heartbeat otherwise.
Rows are grouped by CL, Metals, Agriculture or Crypto, with ETFs in a final
Hedges section. CL lists held shorts, then held longs, then flat rows,
with descending absolute reference USD within each side and no extra divider.
Other groups use descending absolute reference USD alone. Shared names appear once. Reasons are single-line
and truncated to fit. Reference USD uses absolute held shares times published prior
close (target shares for new positions outside CL only), not live marks or send priority.
Its account bridge is `HELD + PENDING + LEFT = TARGET` in signed shares.
`PENDING` is only the outstanding remainder of API-visible working orders;
`TARGET` is the package's post-child position, not the unconstrained target.
`LEFT` is a reconciliation difference and does not authorize a replacement
order. Position and order reads are not atomic and may briefly disagree at fills.
The display also shows prior close, observed session open, last, bid/ask and
estimated gross daily P&L (USD, before fees/dividends). P&L uses prior-close
opening inventory and same-day API-visible fills marked to a recent live
last, and is omitted if inventory does not reconcile. Asterisks mark
unverified/stale last prices or bid/ask pairs that failed quote checks.
Prices appear in an adjacent table in narrower terminals; they do not change
send priority or approval.
Main also displays an indicative XME scenario using the same-date strategy
legs. It anchors to the published integer XME target and adjusts for the
package-beta dollar exposure of stock share deviations (prior closes, rounded
once), with and without visible XME-linked stock orders filling. It nets any
visible XME remainder and is display-only. Missing or ambiguous attribution
blocks the estimate, not the stock runner.
Positions targeted to zero retain their strategy display group when uniquely
attributed by the published strategy legs. The Metals halving generator retains
available betas for live shares targeted to zero; for older legacy packages
missing that exit beta, the XME estimate can recompute it read-only using the
same daily inputs through the package cutoff. It does not rewrite the package.
Use `--color never` for plain logs.

`submit-daily-stock` is a separate real-write command for **one** named stock
child in a formal package. It requires an exact account/date/symbol confirmation,
exclusive account control during the attempt, the default local journal and an
unpaused book. It only submits during the broker-confirmed regular session
(normally 09:30–16:00 ET), and only if the fresh passive limit is within the adverse
25 bps prior-close collar. If a valid passive quote falls on the adverse side,
a reduction or liquidation may instead rest at the nearest protected tick
(sell floor rounded up, buy cap rounded down); additions remain blocked. It
rechecks inventory/working orders and asks for an
exact large-order approval above USD1,000. A send reservation survives restart;
an uncertain outcome or even a rejected attempt is never retried by this tool.

The order is `LMT / DAY / outsideRth=False`; it can fill immediately and can
remain working until the session ends or after the process exits. The pilot does not
automatically cancel, monitor fills after exit, send hedges or send a full
package. Verify the order reference and final status in TWS. Do not run
concurrently with manual changes in the same account. The sender is exercised
against a fake broker in tests; no real order is needed to run the test suite.

Implemented: exact-date formal main/crypto package loading, legacy manifest
checks, daily-child/target inventory identity, whole-share checks, content hash,
SQLite preview audit and persistent per-account pause. New journals start paused.
Changed same-day packages are rejected rather than silently reexecuted.
Orders are sorted by descending absolute USD notional WITHIN stock/hedge phases.
Ordinary remaining deltas below1 share or USD100 are suppressed. Full liquidation
is identified by nonzero opening -> zero daily post-child inventory. Additional
reviewed risk-reduction/corporate-event/error-correction tags can exempt the
notional floor. A remaining trade of at least 15% of the actual nonzero position
(absolute shares, long or short) also bypasses the dollar floor. Opening from
flat does not qualify. No exemption bypasses the quantity boundary or permits fractional
shares. >USD500 warning and >USD1000 human-confirmation flag include parent-child
size to prevent split-size evasion. There is no approval implementation yet.

Partial fills may advance inventory only within opening-to-post-child bounds.
Existing working orders are reserved and left untouched (including manually
adjusted prices); oversized/opposite orders or out-of-bounds manual inventory
require reconciliation, not automatic acceptance. This does NOT reconstruct
historical executions: phase1 trusts explicitly supplied OFFLINE fixtures only.
No broker correction/bust/reconnect exactly-once guarantees are claimed.

FSUGY is temporarily MANUAL_ONLY by operator instruction: observe its actual
inventory and manual orders without automatically submitting, repricing or
liquidating it. No quote is needed to label a manual-only row. This does not
remove its inventory from later filled-inventory hedge calculations or silently
redistribute strategy weight. Removal of the manual-only restriction requires
explicit operator approval; no automatic transition when automation launches.
Hedge changes are always deferred: stock filtering/partial fills invalidate the
old hedge basket, so phase1 never declares those ETF orders executable.

## Run a safe local demo with real package inputs

From repository root (both commands are offline):

```bash
uv run python -m comm_ls.execution resume --book all
uv run python -m comm_ls.execution demo --book main \
  --package targets/2026-11-18 --date 2026-11-18 --brief
uv run python -m comm_ls.execution demo --book crypto \
  --package targets-crypto/2026-11-18 --date 2026-11-18 --brief
uv run python -m comm_ls.execution pause --book all
uv run python -m comm_ls.execution status
```

`resume` only resumes OFFLINE PREVIEWS. It cannot enable live trading. Demo uses
SYNTHETIC quotes at the package previous close and its recorded opening positions,
not today's IB state or market prices. Demo allows historic-date replay. Do not
copy demo output into broker orders. It does not settle the user's separate
decision whether to permit BHP/RIO replenishment after literal inventory halving.

Default state `.execution-local/journal.sqlite3` is ignored by Git, including WAL
and SHM. Never put state in targets or inside a synchronized Git checkout's
tracked files. `--state PATH` before the subcommand selects a different local DB;
the operator is responsible for keeping custom paths untracked and private.

## Offline snapshot contract

`preview` accepts JSON; this is not authenticated evidence and cannot authorize
transmission. `--date` must match snapshot session_date, package date and current
UTC date. It is RTH-only groundwork, NOT an NYSE/holiday/DST calendar validator.
`session_open` is supplied by the fixture, not independently verified. A later
broker/scheduler must calculate it from the exchange calendar and live status.

```json
{
  "account": "U20528890",
  "session_date": "2026-11-18",
  "as_of": "2026-11-18T15:00:00+00:00",
  "complete": true,
  "session_open": true,
  "positions": {"BHP": 4},
  "open_orders": [
    {"id": "example", "account": "U20528890", "symbol": "BHP",
     "remaining_signed": 4, "limit_price": "73.00"}
  ],
  "quotes": {
    "BHP": {"bid": "73.80", "ask": "73.90", "data_type": "live",
            "as_of": "2026-11-18T15:00:00+00:00"}
  }
}
```

Supply ALL nonzero positions and ALL working orders in the account, not only BHP.
Omitted positions mean zero. Snapshot <=30s old, quotes <=10s; future timestamps,
delayed data, invalid/crossed prices or wide spreads fail closed. Quotes must be
USD. Exception JSON maps a symbol to `risk_reduction`, `corporate_event_exit`,
`error_correction` or `liquidation`; it is a reviewed offline input, not broker
approval. Production approval must bind package/hash/account/intent and expiry.

```bash
uv run python -m comm_ls.execution preview --book main \
  --package targets/2026-11-18 --date 2026-11-18 \
  --snapshot /path/to/offline-snapshot.json --brief
```

## Tests and next acceptance gate

```bash
uv run --with pytest pytest tests/test_execution_offline.py -q
uv run ruff check src/comm_ls/execution tests/test_execution_offline.py
```

Next: execution-ID/commission journal, manual-change acknowledgement and
consistent account/order/execution reconciliation beyond read-only observations.
Then add authenticated package readiness and approvals, exchange calendar,
actual-inventory hedge reconstruction, risk budgets/shortability and broader
submission validation with send-before-ack crash/reconnect tests. The operator
selected an explicitly approved tiny live lifecycle probe instead of IB paper;
this does not waive the remaining daily-executor gates. Only after those pass:
Git watcher + daemon/control plane, Mac mini deployment and separately approved
tiny live pilot. Do not attach a live placeOrder call to PREVIEW_ONLY rows.

Authority: docs/mac_mini_ib_execution_design.md and
docs/ib_commissions_and_execution_decisions_2026-11-18.md.

## Read-only IB observation (phase1b)

Keep Gateway **Read-Only API checked**. This command cannot submit, modify,
cancel or bind trading orders. Localhost is fixed, clientId0 is forbidden; no
regulatory snapshot requests are made. Market-data subscriptions are cleaned up
and the connection is disconnected after the bounded observation. Normal market
data/API entitlements must already be active.

```bash
uv run python -m comm_ls.execution inspect-ib \
  --port 4001 --client-id 73 --seconds 12 \
  --symbols SPY XLE XME BHP CE MSTR CLSK HIVE FSUGY --brief
```

`--book main`, `--book crypto` or default `all` selects account allowlists.
U17068182 may appear in managed_accounts but is NOT treated as a trading book.
The reader saves account-specific observations into the local SQLite audit log;
it neither resumes a paused book nor writes any order/target files. Omit `--brief`
for full JSON (contains private account/order/position data; keep it off Git).

Each PRICE side has its own receive timestamp; last/close/size-only ticks do not
refresh bid/ask price age. This is local receive time, not an independently
verified exchange timestamp. A valid unchanged quote may be conservatively marked
stale after10s; do not weaken that gate without a reviewed liveness policy.
Negative sentinel prices become null, wide spreads and missing/aged sides are
flagged. Passing quote checks is NOT an order authorization or proof RTH is open.

`reconciled=False` is deliberate. Positions/orders/executions are separate
requests with races, API visibility/session/client limitations and finite history.
An empty visible list is NOT proof of no manual orders or no past fills. Request
timeouts are recorded explicitly and cause nonzero CLI exit. This observation
schema cannot be passed straight into the offline planner as a completed snapshot.
If the socket/client/session is unavailable, exit safely; no auto-reconnect or
order resubmission. This inspection command is observation, never live execution.
