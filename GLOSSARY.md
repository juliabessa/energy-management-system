# Energy Management System

Shares one charging station's grid capacity among the vehicles charging there,
and tells each charger how much power it may deliver.

## Language

**Station**:
One charging site: its **Grid capacity**, its **Chargers**, and the **Sessions** in progress.
_Avoid_: Site, location

**Grid capacity**:
The most power the **Station** may draw from the grid at this moment, in kW.
_Avoid_: Grid limit, connection size

**Charger**:
A unit with a maximum power shared by all of its **Connectors**, and a minimum power below which it cannot deliver.
_Avoid_: Charge point, EVSE, station

**Connector**:
One plug of a **Charger**, identified by the charger and a number from 1. Holds at most one **Session**.
_Avoid_: Outlet, socket, port

**Session**:
A vehicle connected to a **Connector**, from connect to disconnect, with the vehicle's power limit and its current power request.
_Avoid_: Transaction, charge

**Paused**:
A **Session** held at 0 kW because its **Charger**'s minimum power is above its request or does not fit within the **Charger** or the **Grid capacity**.
_Avoid_: Suspended, queued

**Setpoint**:
The power a **Connector** may deliver right now, in kW.
_Avoid_: Allocation, limit, target

**Station view**:
The **Station** as chargers and operators see it: every **Setpoint** rounded down to 0.01 kW, each **Connector**'s state judged from that rounded value, and the totals that follow from them.
_Avoid_: Snapshot, published state, status
