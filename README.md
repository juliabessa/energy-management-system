# Energy Management System

A load management service for an EV charging station. It shares the station's
grid capacity across concurrent charging sessions in real time, respects every
charger's and vehicle's limits, and pushes new setpoints to chargers within
milliseconds of any event.

It is a FastAPI service in a Docker container. Chargers report events over REST,
operators query station status over REST, and chargers receive setpoint changes
over a Server-Sent Events stream.

## TL;DR

```bash
docker compose up --build                                       # run it: http://localhost:8000/docs
docker compose run --rm tests                                   # test it
EMS_STATION=examples/mixed-ac-dc.yaml docker compose up --build  # start from another station
```

- **Sharing:** max-min fair (water-filling). Every session gets an equal share,
  except that none gets more than it requests or its charger allows, and power
  one session can't use goes to the others. When chargers' minimum powers
  don't all fit, the newest sessions are paused.
  [More](#how-power-is-shared)
- **Real time:** every event recomputes all setpoints before responding, and
  changes are pushed to every affected charger over Server-Sent Events. On a
  40-connector station, 41 events reach the stream in about 70 ms in total;
  the brief asks for under 1 s per event.
  [More](#real-time)
- **Trade-offs:**
  - State is in memory with a single worker: simple and atomic, but a restart
    loses sessions.
  - Setpoints are rounded down to 0.01 kW, so published values never exceed a
    limit.
  - Battery storage (BESS) and OCPP are out of scope, with notes on how they
    would fit. [More](#out-of-scope)
- **Try it:** follow the [Walkthrough](#walkthrough) (the brief's scenario,
  step by step with curl), or pick a [Scenario](#scenarios) (minimum power and
  pausing, a 20-charger AC/DC station).

## Contents

- [Quick start](#quick-start)
- [Walkthrough](#walkthrough)
- [Scenarios](#scenarios)
- [Configuration](#configuration)
- [API](#api)
- [Design decisions and trade-offs](#design-decisions-and-trade-offs)
- [Alternatives considered](#alternatives-considered)
- [Testing](#testing)
- [Development](#development)

## Quick start

```bash
docker compose up --build
```

- API: <http://localhost:8000/api/v1/station>
- Interactive API docs (Swagger UI): <http://localhost:8000/docs>
- Health check: <http://localhost:8000/health>

The station starts with the example from the brief: a 400 kW grid connection and
two 300 kW chargers, each with two CCS connectors. To start from another
station, see [Scenarios](#scenarios).

Run the test suite, also with nothing but Docker:

```bash
docker compose run --rm tests
```

## Walkthrough

This replays the brief's scenario: one vehicle takes all the power, a second
arrives and the power is shared, the first leaves and the second takes all it
wants.

**1. Watch the setpoints.** In one terminal, open the stream that chargers
listen to:

```bash
curl -N http://localhost:8000/api/v1/setpoints/stream
```

It starts with a snapshot of every connector's setpoint. On a freshly started
service `seq` is 0; later it is the number of the latest change event.

```
id: 0
event: snapshot
data: {"seq": 0, "setpoints": [{"charger_id": "CP-1", "connector": 1, "setpoint_kw": 0.0}, ...]}
```

**2. The first vehicle connects** to CP-1, connector 1. It can take 350 kW:

```bash
curl -X POST http://localhost:8000/api/v1/chargers/CP-1/connectors/1/session \
  -H 'Content-Type: application/json' -d '{"vehicle_max_power_kw": 350}'
```

The response carries the connector's new setpoint: 300 kW, because the
charger's own limit is 300 kW. The stream shows:

```
id: 1
event: setpoints
data: {"seq": 1, "changes": [{"charger_id": "CP-1", "connector": 1, "setpoint_kw": 300.0}]}
```

**3. A second vehicle connects** to CP-2:

```bash
curl -X POST http://localhost:8000/api/v1/chargers/CP-2/connectors/1/session \
  -H 'Content-Type: application/json' -d '{"vehicle_max_power_kw": 300}'
```

The 400 kW grid is now shared equally. The first vehicle's charger is told to
lower its power in the same event, although it sent nothing:

```
id: 2
event: setpoints
data: {"seq": 2, "changes": [{"charger_id": "CP-1", "connector": 1, "setpoint_kw": 200.0}, {"charger_id": "CP-2", "connector": 1, "setpoint_kw": 200.0}]}
```

**4. The second vehicle's demand drops** as it moves along its charging curve:

```bash
curl -X PATCH http://localhost:8000/api/v1/chargers/CP-2/connectors/1/session \
  -H 'Content-Type: application/json' -d '{"requested_power_kw": 80}'
```

CP-2 gets the 80 kW it asked for, and CP-1 gets the rest, up to its 300 kW limit:

```
id: 3
event: setpoints
data: {"seq": 3, "changes": [{"charger_id": "CP-1", "connector": 1, "setpoint_kw": 300.0}, {"charger_id": "CP-2", "connector": 1, "setpoint_kw": 80.0}]}
```

**5. The first vehicle leaves:**

```bash
curl -X DELETE http://localhost:8000/api/v1/chargers/CP-1/connectors/1/session
```

Only CP-1's setpoint changes. The second vehicle already gets the 80 kW it
asks for, so it keeps it, and 320 kW is free for the next arrival:

```
id: 4
event: setpoints
data: {"seq": 4, "changes": [{"charger_id": "CP-1", "connector": 1, "setpoint_kw": 0.0}]}
```

**6. Check the station** as an operator would:

```bash
curl http://localhost:8000/api/v1/station
```

This returns the grid capacity, the power allocated and still available, and
every charger and connector with its state, session and setpoint.

## Scenarios

[`config/`](config/) holds ready-made stations. Pick one with `EMS_STATION`
(a path inside `config/`):

```bash
EMS_STATION=examples/mixed-ac-dc.yaml docker compose up --build
```

In PowerShell: `$env:EMS_STATION="examples/mixed-ac-dc.yaml"; docker compose up --build`.

| File | Station | Shows |
|---|---|---|
| [`station.yaml`](config/station.yaml) (default) | The brief's example: 400 kW grid, 2 x 300 kW chargers, 2 connectors each | Sharing, the [Walkthrough](#walkthrough) |
| [`examples/minimum-power.yaml`](config/examples/minimum-power.yaml) | 100 kW grid, 3 x 150 kW DC chargers that can't run below 40 kW | Pausing when minimum powers don't all fit |
| [`examples/mixed-ac-dc.yaml`](config/examples/mixed-ac-dc.yaml) | 2000 kW grid, 20 chargers (40 connectors): 10 x AC 22 kW, 6 x DC 150 kW, 4 x DC 300 kW | A large station mixing low and high power |

To try any other layout, edit a file in `config/` (see
[Configuration](#configuration)) and run `docker compose up` again.

### Minimum power and pausing

```bash
api=http://localhost:8000/api/v1
connect() { curl -s -X POST "$api/chargers/$1/connectors/1/session" \
  -H 'Content-Type: application/json' -d '{"vehicle_max_power_kw": 200}'; }

connect DC-1    # DC-1 100: limited by the grid
connect DC-2    # DC-1 50, DC-2 50
connect DC-3    # DC-3 paused: 3 x 40 kW minimums don't fit in 100 kW; it arrived last

# DC-2's demand drops below its charger's 40 kW minimum: DC-2 is paused instead,
# and DC-3 starts. DC-1 50, DC-3 50.
curl -s -X PATCH "$api/chargers/DC-2/connectors/1/session" \
  -H 'Content-Type: application/json' -d '{"requested_power_kw": 30}'

curl -s -X DELETE "$api/chargers/DC-1/connectors/1/session"    # DC-3 100
```

Paused sessions show `"state": "occupied"` and `"paused": true` in
`GET /api/v1/station`.

### A large mixed AC/DC station

Plug a car into all 40 connectors (AC cars take 11 kW, DC cars 350 kW):

```bash
api=http://localhost:8000/api/v1
for charger in AC22-{1..10} DC150-{1..6} DC300-{1..4}; do
  case $charger in AC*) kw=11 ;; *) kw=350 ;; esac
  for connector in 1 2; do
    curl -s -o /dev/null -X POST "$api/chargers/$charger/connectors/$connector/session" \
      -H 'Content-Type: application/json' -d "{\"vehicle_max_power_kw\": $kw}"
  done
done
curl -s "$api/setpoints"
```

Then lower the grid capacity with
`curl -X PATCH "$api/station" -H 'Content-Type: application/json' -d '{"grid_capacity_kw": 300}'`:

| Grid | AC 22 kW | DC 150 kW | DC 300 kW | Why |
|---|---|---|---|---|
| 2000 kW | 11 | 75 | 110 | Each charger type reaches its own limit: AC cars get all they want, each DC 150 splits 150 between its two cars, the DC 300 cars share the rest |
| 300 kW | 5 | 10 | 10 | The fair level (5) is below the DC chargers' 10 kW minimum, so DC cars are held at 10 and AC cars share the rest |
| 150 kW | 4.5 | 10 for the 6 oldest, 0 for the rest | 0 | Not every minimum fits: the oldest sessions keep theirs and the 14 newest DC sessions are paused |

## Configuration

The service reads one YAML file at startup, from the path in `EMS_CONFIG`
(default `config/station.yaml`). Compose mounts the `config/` folder and loads
`station.yaml`, or the file named by `EMS_STATION` (see [Scenarios](#scenarios)).

```yaml
grid_capacity_kw: 400        # station's grid connection

chargers:
  - id: CP-1                 # used in URLs: letters, digits, . _ -
    max_power_kw: 300        # shared by all of this charger's connectors
    min_power_kw: 0          # optional: lowest power a session can run at
    connectors: 2            # numbered 1..n
```

The file is validated on startup. If it is invalid, the service refuses to
start and says what is wrong:

```
ERROR: Station config /config/station.yaml is invalid:
  - chargers[0].connectors: Input should be greater than or equal to 1
```

Unknown keys are rejected, so a typo such as `conectors:` is caught rather than
ignored.

## API

All endpoints are under `/api/v1`, except `/health`. The full contract, with
request and response schemas, is in Swagger UI at `/docs`.

### Charger events

| Endpoint | Event | Body |
|---|---|---|
| `POST /chargers/{id}/connectors/{n}/session` | Vehicle connects | `{"vehicle_max_power_kw": 350}` |
| `PATCH /chargers/{id}/connectors/{n}/session` | Vehicle's demand changes | `{"requested_power_kw": 120}` |
| `DELETE /chargers/{id}/connectors/{n}/session` | Vehicle disconnects | |
| `PUT /chargers/{id}/status` | Charger fault or recovery | `{"status": "unavailable"}` |

Each event recomputes every setpoint before it responds. The response carries
the affected connector's state and new setpoint, and the change is pushed to
the stream.

- A new session starts by requesting the vehicle's full limit.
- A request above the vehicle's limit is capped to it. A request of 0 means
  connected but not charging.
- An unavailable charger keeps its sessions, but they get 0 kW and its power
  goes to the other chargers. When it becomes available again, its sessions
  keep their original arrival order: if minimum powers no longer all fit, they
  can pause sessions that arrived later on other chargers.

### Station status (operations)

| Endpoint | Returns |
|---|---|
| `GET /station` | Grid capacity, power allocated and available, and every charger and connector with its state, session and setpoint |
| `PATCH /station` | Changes the grid capacity, e.g. on a signal from the grid operator: `{"grid_capacity_kw": 250}` |
| `GET /setpoints` | The current setpoint of every connector |

A connector's `state` is one of:

| State | Meaning |
|---|---|
| `available` | No vehicle connected |
| `charging` | Vehicle connected, setpoint above 0 |
| `occupied` | Vehicle connected, published setpoint 0: it requests 0 kW, or it is paused (`session.paused`) |
| `unavailable` | The charger is unavailable |

### Setpoint stream

`GET /setpoints/stream` is a [Server-Sent Events](https://html.spec.whatwg.org/multipage/server-sent-events.html)
stream:

- First, one `snapshot` event with every connector's setpoint:
  `{"seq": n, "setpoints": [...]}`.
- Then, after each recalculation, one `setpoints` event listing only the
  connectors whose setpoint changed: `{"seq": n + 1, "changes": [...]}`.
- `seq` increases by 1 per event. A gap means events were missed; reconnecting
  gives a fresh snapshot.
- An idle stream receives a `: keep-alive` comment every 15 s.
- A client that stops reading is disconnected once 100 events are waiting for
  it, rather than buffered forever. It reconnects and gets a fresh snapshot.

### Errors

| Status | When |
|---|---|
| 404 | Unknown charger or connector (including a connector that isn't a number) |
| 409 | Not allowed in the current state: connector already in use, charger unavailable, no session to change |
| 422 | Invalid body, e.g. negative or infinite power, or an unknown field |

Errors have a readable `detail`, e.g. `{"detail": "Charger CP-1 is unavailable"}`.

## Design decisions and trade-offs

### How power is shared

The allocator ([`src/ems/domain/allocator.py`](src/ems/domain/allocator.py)) is
a pure function: station limits and sessions in, a setpoint per session out.

1. **Inactive sessions get nothing.** Sessions on an unavailable charger, or
   requesting 0 kW, get 0 kW.
2. **Minimum power.** A charger cannot deliver less than its `min_power_kw`,
   so a session gets at least that or is paused at 0 kW. A session requesting
   less than the minimum is paused. The others are admitted oldest first; one
   whose minimum no longer fits within its charger or the grid is paused.
   Without this, a full station would give every vehicle a share too small to
   charge at all. Older sessions keep their power, and no session is paused
   that could have fitted.
3. **Max-min fair sharing (water-filling).** All running sessions rise together
   to a common level. Each stops at its cap (its request or its charger's
   limit), and each charger stops when its connectors together reach its limit.
   Power that one session cannot use flows to the others, so no power sits idle
   while a vehicle wants more.

The charger and grid limits nest: connectors share a charger, chargers share
the grid. The allocator first finds the level at which each charger's limit
binds and lowers its sessions' caps to it, which reduces the problem to a
single grid-wide water level. Each level is solved exactly rather than by
iteration.

Example: a 400 kW grid, CP-1 limited to 100 kW with two vehicles, CP-2 with one
vehicle; all three want 300 kW. An equal split would give 133 kW each, but CP-1
can only deliver 100 kW. Its vehicles get 50 kW each and CP-2's vehicle gets
the remaining 300 kW.

### Real time

Every event recomputes all setpoints synchronously, before the response is
sent: the allocation is never stale. Recomputing is cheap: in the end-to-end
test on the 20-charger station, 41 events (40 vehicles connecting, then a grid
change that moves all 40 setpoints at once) reach the stream in about 70 ms in
total.

The harder part is reaching the *other* chargers: when a second vehicle
arrives, the first vehicle's charger must lower its power, but only the
second charger made a request. The REST response cannot reach it, so setpoint
changes are pushed over Server-Sent Events. I chose SSE over:

- **polling**, which adds delay and load, and makes the 1 s target depend on the
  polling interval;
- **webhooks** to each charger, which would need every (simulated) charger to
  run an HTTP server;
- **WebSockets**, which are two-way, as OCPP is; only server-to-charger push is
  needed here, and SSE does that over plain HTTP.

End-to-end tests check that changes, including those for chargers that sent
no event, arrive in under 1 s.

### Rounding

The allocator works in `float`. Setpoints and totals are published rounded
*down* to 0.01 kW, so the values clients see never add up to more than the grid
or a charger can deliver. Three vehicles sharing 400 kW get 133.33 kW each,
399.99 kW in total. `Decimal` would not help inside the allocator: 400 / 3 is
inexact in any base-10 representation too.

### Charging curves

A vehicle's charging curve is reported as a series of power requests
(`PATCH .../session`), sent by the charger as the vehicle's demand changes.
The alternative is to send the whole curve (state of charge to kW) on connect
and have the service work out the state of charge over time. That needs a
simulated clock and energy accounting, which only makes sense together with
the battery storage below.

### State, concurrency and storage

- The station's state is **in memory**, behind a small repository interface
  ([`src/ems/repository.py`](src/ems/repository.py)). A restart resets all
  sessions. For a demo and a single station this keeps the focus on the
  allocation logic.
- The service runs **one uvicorn worker**. Endpoints are `async` and never
  await while changing state, so every event is applied in one step and two
  requests cannot interleave.
- Running several workers or replicas would need the state in a shared store
  (e.g. Postgres or Redis) with locking around each event, and the setpoint
  stream fed from that store.
- The station's layout is read from the config file at startup. Chargers cannot
  be added or removed at runtime; only the grid capacity and charger
  availability change.

### Code structure

```
src/ems/
  domain/          pure Python, no framework imports
    allocator.py   the allocation algorithm
    station.py     live state; every change recomputes the allocation
    errors.py      domain errors (mapped to 404 / 409)
  view.py          the Station view: what chargers and operators see
                   (rounded setpoints, connector states, totals)
  services.py      one use case per event: load, apply, save, publish
  streaming.py     setpoint change detection and fan-out to subscribers
  repository.py    in-memory station storage
  config.py        YAML loading and validation
  api/             FastAPI routes, schemas, SSE framing, error mapping
  main.py          app factory
```

REST responses and the setpoint stream are both built from the Station view,
so they always publish the same values. Domain terms are defined in
[`GLOSSARY.md`](GLOSSARY.md).

### Out of scope

- **Battery storage (BESS).** The brief marks it optional. It would fit in
  without changing the algorithm: the allocator takes one capacity number, which
  would become "grid capacity plus what the battery can discharge right now".
  Spare grid power would charge the battery. What it adds is state over time
  (the battery's charge in kWh), a clock to update it, and a policy for when to
  discharge.
- **OCPP.** Real chargers speak OCPP over WebSockets. The REST events here
  correspond to OCPP 1.6's `StartTransaction`, `MeterValues` and
  `StopTransaction` (`TransactionEvent` in OCPP 2.0.1), and a setpoint to
  `SetChargingProfile`. An OCPP gateway could translate
  between the two.
- **Phases, current and voltage.** Everything is modelled in kW.
- **Authentication.** In production, chargers and operations would need
  separate credentials.

## Alternatives considered

| Algorithm | Why not (here) |
|---|---|
| Equal split | Wastes power: a vehicle that takes less than its share leaves the rest unused |
| Proportional to demand | Large requesters dominate; still needs extra passes for limits |
| First come, first served | The second vehicle may get almost nothing; drivers waiting at a fast charger expect a fair share |
| Deadline-aware (earliest deadline first) | Needs departure times and energy needs, which fast-charging drivers rarely give |
| Optimisation / model predictive control | The right tool with a BESS and time-of-use prices; too heavy to keep under 1 s and deterministic without them |

Natural next steps:

- **Weighted fair share** for priority tiers (fleet, subscription): each session
  rises at `level × weight`. It is a small change to the water-filling step.
- **Ramp limits and hysteresis** before running against real chargers: ignore
  setpoint changes below a threshold and limit how fast a setpoint may rise, so
  chargers don't oscillate.
- **A safety margin** on the grid capacity (e.g. allocate 95 %), because
  measured consumption lags behind setpoints.

## Testing

With Docker only:

```bash
docker compose run --rm tests                 # the whole suite
docker compose run --rm tests -k allocator    # arguments go to pytest
```

With [uv](https://docs.astral.sh/uv/): `uv run pytest`.

The tests cover:

- **the allocator**: the brief's scenarios and edge cases; a 20-charger station
  mixing AC and DC chargers, with results worked out by hand; and Hypothesis
  property tests on random stations, from 1 charger to 20 of real AC and DC
  types (limits never exceeded, no power left idle while a session wants more,
  equal shares, no needless pausing, input order irrelevant);
- **the API**: every endpoint, error and connector state, over HTTP;
- **the setpoint stream**: against a real uvicorn server, on the brief's
  station and on the 20-charger one, including the 1 s delivery target;
- **configuration**: every validation rule and startup failure, and that every
  file in `config/` is valid.

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs lint and tests,
then builds the image with Compose, waits for the health check, runs a smoke
test and runs the test suite in Docker.

## Development

Requires [uv](https://docs.astral.sh/uv/). It installs Python 3.14 if needed.

```bash
uv sync                    # create .venv with all dependencies
uv run pytest              # run the tests
uv run ruff check .        # lint
uv run ruff format .       # format

EMS_CONFIG=config/station.yaml uv run uvicorn ems.main:app_from_env --factory --reload
```
