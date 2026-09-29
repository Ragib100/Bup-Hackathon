"""Simulator payload models. Lenient on purpose (judge rule): unknown fields are ignored,
statuses/fuels are plain strings, timestamps may or may not carry a timezone."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

FuelMap = dict[str, float]  # fuel type -> liters; fuel types come from the data


class Fuel(StrEnum):
    """Known fuels (for validation/UI). Logic must still iterate the data's keys, not this enum."""

    DIESEL = "DIESEL"
    PETROL = "PETROL"
    OCTANE = "OCTANE"


class SimModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Instance(SimModel):
    tick: int
    sim_time: str
    tick_minutes: int = 15
    status: str = "PAUSED"
    seed: int | None = None
    scenario_id: str | None = None

    def time_at(self, tick: int) -> datetime:
        from datetime import timedelta

        base = datetime.fromisoformat(self.sim_time).replace(tzinfo=None)
        return base + timedelta(minutes=(tick - self.tick) * self.tick_minutes)


class Region(SimModel):
    id: str
    name: str = ""
    demand_factor: float = 1.0


class Depot(SimModel):
    id: str
    name: str = ""
    region_id: str = ""
    status: str
    dispatch_capacity_per_tick: float
    capacity: FuelMap
    inventory: FuelMap


class Station(SimModel):
    id: str
    name: str = ""
    region_id: str = ""
    status: str
    demand_profile: str | None = None
    demand_multiplier: float = 1.0
    capacity: FuelMap
    inventory: FuelMap


class Route(SimModel):
    id: str
    source_depot_id: str
    destination_station_id: str
    transit_ticks: int
    max_shipment: float
    status: str


class SupplyArrival(SimModel):
    id: str
    depot_id: str
    fuel_type: str
    quantity: float
    planned_tick: int
    actual_tick: int | None = None
    status: str


class SimEvent(SimModel):
    id: int | str
    type: str
    start_tick: int
    end_tick: int | None = None
    status: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class Allocation(SimModel):
    id: int
    idempotency_key: str
    source_depot_id: str
    destination_station_id: str
    route_id: str
    fuel_type: str
    quantity: float
    created_tick: int
    departure_tick: int | None = None
    expected_arrival_tick: int | None = None
    actual_arrival_tick: int | None = None
    status: str
    failure_reason: str | None = None


class DemandRow(SimModel):
    station_id: str
    fuel_type: str
    tick: int
    demand_liters: float
    served_liters: float = 0.0
    unmet_liters: float = 0.0


class Metrics(SimModel):
    served_demand_liters: float = 0.0
    unmet_demand_liters: float = 0.0
    service_level: float = 1.0
    allocation_liters: float = 0.0
    allocation_failures: int = 0


ACTIVE_ALLOCATION = {"PENDING", "IN_TRANSIT"}


class Snapshot(SimModel):
    """Everything the intelligence layer needs for one tick."""

    stale: bool = False
    instance: Instance
    regions: list[Region]
    depots: list[Depot]
    stations: list[Station]
    routes: list[Route]
    supply_arrivals: list[SupplyArrival]
    events: list[SimEvent]
    allocations: list[Allocation]
    demand_history: list[DemandRow] = Field(default_factory=list)  # not persisted (lives in the sim)
    metrics: Metrics

    @property
    def tick(self) -> int:
        return self.instance.tick

    def depot(self, depot_id: str) -> Depot | None:
        return next((d for d in self.depots if d.id == depot_id), None)

    def station(self, station_id: str) -> Station | None:
        return next((s for s in self.stations if s.id == station_id), None)

    def route(self, route_id: str) -> Route | None:
        return next((r for r in self.routes if r.id == route_id), None)

    def region_factor(self, region_id: str) -> float:
        return next((r.demand_factor for r in self.regions if r.id == region_id), 1.0)

    def arrival_tick(self, a: Allocation) -> int:
        """Arrival tick as the sim labels it (departure + transit). PENDING has none yet: it departs on the
        tick it was created (sim-probes.md A), so estimate created + transit. Fuel lands after that tick's row."""
        if a.expected_arrival_tick is not None:
            return a.expected_arrival_tick
        route = self.route(a.route_id)
        return max(a.created_tick, self.tick) + (route.transit_ticks if route else 2)
