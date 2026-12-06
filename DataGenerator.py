#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from enum import IntEnum
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from config import SUPPORTED_RECORD_RANGE, Config, utc_offset_string

GENERATOR_VERSION = "1.0.0"
EARTH_RADIUS_KM = 6371.0088
KM_PER_DEGREE = EARTH_RADIUS_KM * math.pi / 180.0
INF_DWELL = 1.0e7


class Slot(IntEnum):
    HOME_START = 0
    HUB_HOME_OUT = 1
    HUB_WORK_OUT = 2
    WORK = 3
    RETAIL_1 = 4
    RETAIL_2 = 5
    HUB_WORK_BACK = 6
    HUB_HOME_BACK = 7
    HOME_END = 8


class CustomerSegment(IntEnum):
    A_ONLY = 0
    B_ONLY = 1
    BOTH = 2
    NONE = 3


class Persona(IntEnum):
    COMMUTER = 0
    HYBRID = 1
    LOCAL = 2


NUM_SLOTS = len(Slot)

OUTPUT_SCHEMA = pa.schema([
    ("DeviceID", pa.string()),
    ("Latitude", pa.float64()),
    ("Longitude", pa.float64()),
    ("Timestamp", pa.string()),
])


class GeoProjector:
    def __init__(self, cfg: Config):
        self.origin_lat = cfg.lat_min
        self.origin_lon = cfg.lon_min
        mid_lat_rad = math.radians((cfg.lat_min + cfg.lat_max) * 0.5)
        self.scale_y = KM_PER_DEGREE
        self.scale_x = KM_PER_DEGREE * math.cos(mid_lat_rad)
        self.width_km = (cfg.lon_max - cfg.lon_min) * self.scale_x
        self.height_km = (cfg.lat_max - cfg.lat_min) * self.scale_y

    def latlon_to_xy(self, lat, lon):
        return (lon - self.origin_lon) * self.scale_x, (lat - self.origin_lat) * self.scale_y

    def xy_to_latlon(self, x, y):
        return self.origin_lat + y / self.scale_y, self.origin_lon + x / self.scale_x


def clamp_coords(points, projector: GeoProjector, margin_km: float) -> np.ndarray:
    arr = np.array(points, dtype=float)
    arr[..., 0] = np.clip(arr[..., 0], margin_km, projector.width_km - margin_km)
    arr[..., 1] = np.clip(arr[..., 1], margin_km, projector.height_km - margin_km)
    return arr


def sample_uniform_xy(rng, count: int, projector: GeoProjector, margin_km: float) -> np.ndarray:
    xs = rng.uniform(margin_km, projector.width_km - margin_km, count)
    ys = rng.uniform(margin_km, projector.height_km - margin_km, count)
    return np.column_stack([xs, ys])


def sample_ring_xy(rng, centers: np.ndarray, count: int, r_min: float, r_max: float,
                   projector: GeoProjector, margin_km: float) -> np.ndarray:
    base = centers[np.arange(count) % len(centers)]
    theta = rng.uniform(0.0, 2.0 * np.pi, count)
    radius = rng.uniform(r_min, r_max, count)
    offset = np.column_stack([radius * np.cos(theta), radius * np.sin(theta)])
    return clamp_coords(base + offset, projector, margin_km)


def weighted_row_sample(rng, weight_matrix: np.ndarray) -> np.ndarray:
    cumulative = np.cumsum(weight_matrix, axis=1)
    cumulative /= cumulative[:, -1:]
    draws = rng.random((weight_matrix.shape[0], 1))
    return np.minimum((draws > cumulative).sum(axis=1), weight_matrix.shape[1] - 1)


def synthesize_device_ids(seed: int, offset: int, count: int) -> np.ndarray:
    mask = (1 << 64) - 1
    salt = np.uint64((seed * 0x9E3779B97F4A7C15 + 0x632BE59BD9B4E019) & mask)
    indices = np.arange(offset, offset + count, dtype=np.uint64)
    with np.errstate(over="ignore"):
        val = indices + salt
        val = (val ^ (val >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        val = (val ^ (val >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        val = val ^ (val >> np.uint64(31))
    return np.array([f"DEV_{h:016X}" for h in val.tolist()], dtype=object)


@dataclass
class UrbanGrid:
    stores: np.ndarray
    residential: np.ndarray
    residential_weights: np.ndarray
    workplaces: np.ndarray
    workplace_weights: np.ndarray
    hubs: np.ndarray
    other_retail: np.ndarray
    other_retail_weights: np.ndarray


def construct_urban_grid(cfg: Config, projector: GeoProjector, rng) -> UrbanGrid:
    margin = cfg.boundary_margin_km
    if projector.width_km <= 2 * margin or projector.height_km <= 2 * margin:
        raise ValueError("City bounding box is too small for the configured boundary_margin_km")

    stores = np.vstack([
        projector.latlon_to_xy(*cfg.store_a),
        projector.latlon_to_xy(*cfg.store_b),
    ]).astype(float)

    def place_zones(total: int) -> np.ndarray:
        near_count = min(total, int(round(total * cfg.zone_share_near_stores)))
        near_pts = sample_ring_xy(rng, stores, near_count, *cfg.near_store_radius_km, projector, margin)
        far_pts = sample_uniform_xy(rng, total - near_count, projector, margin)
        return np.vstack([near_pts, far_pts])

    def normalized_weights(total: int) -> np.ndarray:
        raw = rng.lognormal(0.0, 0.5, total)
        return raw / raw.sum()

    res_pts = place_zones(cfg.n_residential_zones)
    work_pts = place_zones(cfg.n_workplace_zones)

    hub_total = cfg.n_transport_hubs
    hub_near_count = min(hub_total, 2 * cfg.hubs_near_each_store)
    hubs = np.vstack([
        sample_ring_xy(rng, stores, hub_near_count, *cfg.hub_near_store_radius_km, projector, margin),
        sample_uniform_xy(rng, hub_total - hub_near_count, projector, margin),
    ])

    other_pts = sample_uniform_xy(rng, cfg.n_other_commercial_centers, projector, margin)
    for _ in range(200):
        min_dist = np.minimum(
            np.linalg.norm(other_pts - stores[0], axis=1),
            np.linalg.norm(other_pts - stores[1], axis=1),
        )
        too_close = min_dist < cfg.other_center_min_store_distance_km
        if not too_close.any():
            break
        other_pts[too_close] = sample_uniform_xy(rng, int(too_close.sum()), projector, margin)

    return UrbanGrid(
        stores=stores,
        residential=res_pts,
        residential_weights=normalized_weights(len(res_pts)),
        workplaces=work_pts,
        workplace_weights=normalized_weights(len(work_pts)),
        hubs=hubs,
        other_retail=other_pts,
        other_retail_weights=normalized_weights(len(other_pts)),
    )


@dataclass
class DevicePopulation:
    ids: np.ndarray
    home_xy: np.ndarray
    work_xy: np.ndarray
    persona: np.ndarray
    home_hub_idx: np.ndarray
    work_hub_idx: np.ndarray
    uses_transit: np.ndarray
    leave_mean_h: np.ndarray
    work_dwell_mean_h: np.ndarray
    workday_mask: np.ndarray
    segment: np.ndarray
    store_a_pref: np.ndarray
    weekly_visits: np.ndarray
    ping_keep_prob: np.ndarray


class TrajectoryEngine:
    def __init__(self, cfg: Config, projector: GeoProjector, grid: UrbanGrid):
        self.cfg = cfg
        self.projector = projector
        self.grid = grid

        tz_offset, _ = utc_offset_string(cfg)
        sim_dates = [cfg.start_date + timedelta(days=offset) for offset in range(cfg.num_days)]
        holiday_set = set(cfg.holidays)

        self.day_of_week = np.array([d.weekday() for d in sim_dates])
        self.is_weekend = np.array([d.weekday() >= 5 or d in holiday_set for d in sim_dates])
        self.date_labels = np.array([d.isoformat() for d in sim_dates], dtype=object)
        self.time_labels = np.array(
            [f" {s // 3600:02d}:{(s // 60) % 60:02d}:{s % 60:02d}{tz_offset}" for s in range(86400)],
            dtype=object,
        )
        self.hourly_profile = np.asarray(cfg.hourly_ping_activity, dtype=float)

    def simulate_chunk(self, chunk_id: int, start_idx: int, device_count: int) -> pd.DataFrame:
        rng = np.random.default_rng(np.random.SeedSequence([self.cfg.seed, 1, chunk_id]))
        pop = self._create_population(rng, start_idx, device_count)
        return self._run_simulation(rng, pop)

    def _create_population(self, rng, start_idx: int, n: int) -> DevicePopulation:
        cfg, grid, proj = self.cfg, self.grid, self.projector
        ids = synthesize_device_ids(cfg.seed, start_idx, n)

        res_idx = rng.choice(len(grid.residential_weights), size=n, p=grid.residential_weights)
        home_xy = clamp_coords(
            grid.residential[res_idx] + rng.normal(0.0, cfg.residential_spread_km, (n, 2)),
            proj,
            0.05,
        )

        persona = rng.choice(3, size=n, p=np.asarray(cfg.persona_shares))
        employed = persona != Persona.LOCAL

        dist_hw = np.linalg.norm(home_xy[:, None, :] - grid.workplaces[None, :, :], axis=2)
        work_idx = weighted_row_sample(
            rng, grid.workplace_weights[None, :] * np.exp(-dist_hw / cfg.workplace_distance_decay_km)
        )
        raw_work = clamp_coords(
            grid.workplaces[work_idx] + rng.normal(0.0, cfg.workplace_spread_km, (n, 2)),
            proj,
            0.05,
        )
        work_xy = np.where(employed[:, None], raw_work, home_xy)

        def closest_hub(coords: np.ndarray) -> np.ndarray:
            return np.linalg.norm(coords[:, None, :] - grid.hubs[None, :, :], axis=2).argmin(axis=1)

        home_hub = closest_hub(home_xy)
        work_hub = closest_hub(work_xy)
        manhattan_commute = np.abs(home_xy - work_xy).sum(axis=1)
        uses_transit = (
            employed
            & (rng.random(n) < cfg.transit_share)
            & (home_hub != work_hub)
            & (manhattan_commute >= cfg.transit_min_commute_km)
        )

        leave_mean = np.clip(rng.normal(cfg.weekday_leave_mean_h, cfg.weekday_leave_device_sd_h, n), 6.5, 10.5)
        work_dwell_mean = np.clip(rng.normal(cfg.work_dwell_mean_h, cfg.work_dwell_device_sd_h, n), 6.0, 10.0)

        day_ranks = rng.random((n, 5)).argsort(axis=1).argsort(axis=1)
        workday_mask = np.zeros((n, 5), dtype=bool)
        workday_mask[persona == Persona.COMMUTER] = True
        hybrid_mask = persona == Persona.HYBRID
        workday_mask[hybrid_mask] = day_ranks[hybrid_mask] < cfg.hybrid_office_days

        store_a, store_b = grid.stores
        dist_a = np.linalg.norm(home_xy - store_a, axis=1)
        dist_b = np.linalg.norm(home_xy - store_b, axis=1)
        dist_a = np.where(employed, np.minimum(dist_a, np.linalg.norm(work_xy - store_a, axis=1)), dist_a)
        dist_b = np.where(employed, np.minimum(dist_b, np.linalg.norm(work_xy - store_b, axis=1)), dist_b)

        decay = cfg.store_distance_decay_km
        cust_prob = np.clip(
            cfg.store_customer_base_prob
            + cfg.store_customer_proximity_boost * np.exp(-np.minimum(dist_a, dist_b) / decay),
            0.0,
            0.95,
        )
        is_customer = rng.random(n) < cust_prob
        shares = cfg.store_segment_shares
        seg_weights = np.column_stack([
            shares[0] * np.exp(-dist_a / decay),
            shares[1] * np.exp(-dist_b / decay),
            shares[2] * np.exp(-(dist_a + dist_b) / (2.0 * decay)),
        ]) + 1e-12
        segment = np.where(is_customer, weighted_row_sample(rng, seg_weights), CustomerSegment.NONE)

        store_a_pref = rng.beta(2.0, 2.0, n)
        weekly_visits = np.clip(
            rng.lognormal(math.log(cfg.retail_visits_per_week_median), cfg.retail_visits_per_week_sigma, n),
            0.2,
            7.0,
        )
        keep_prob = np.clip(
            rng.normal(cfg.device_keep_prob_mean, cfg.device_keep_prob_sd, n),
            *cfg.device_keep_prob_bounds,
        )

        return DevicePopulation(
            ids=ids,
            home_xy=home_xy,
            work_xy=work_xy,
            persona=persona,
            home_hub_idx=home_hub,
            work_hub_idx=work_hub,
            uses_transit=uses_transit,
            leave_mean_h=leave_mean,
            work_dwell_mean_h=work_dwell_mean,
            workday_mask=workday_mask,
            segment=segment,
            store_a_pref=store_a_pref,
            weekly_visits=weekly_visits,
            ping_keep_prob=keep_prob,
        )

    def _select_retail_destination(self, rng, pop: DevicePopulation, dev_idx: np.ndarray,
                                   anchor_xy: np.ndarray) -> np.ndarray:
        cfg, grid = self.cfg, self.grid
        total = len(dev_idx)
        seg = pop.segment[dev_idx]
        is_loyal = rng.random(total) < cfg.store_loyalty
        prefers_a = rng.random(total) < pop.store_a_pref[dev_idx]

        chosen_store = np.where(
            seg == CustomerSegment.A_ONLY,
            0,
            np.where(seg == CustomerSegment.B_ONLY, 1, np.where(prefers_a, 0, 1)),
        )
        visit_target_store = (seg != CustomerSegment.NONE) & is_loyal

        dist_other = np.linalg.norm(anchor_xy[:, None, :] - grid.other_retail[None, :, :], axis=2)
        other_idx = weighted_row_sample(
            rng, grid.other_retail_weights[None, :] * np.exp(-dist_other / cfg.other_retail_decay_km) + 1e-12
        )

        target_xy = grid.stores[chosen_store] + rng.normal(0.0, cfg.store_spread_km, (total, 2))
        other_xy = grid.other_retail[other_idx] + rng.normal(0.0, cfg.commercial_spread_km, (total, 2))
        return clamp_coords(np.where(visit_target_store[:, None], target_xy, other_xy), self.projector, 0.0)

    def _sample_retail_dwell_sec(self, rng, count: int, is_weekend: np.ndarray) -> np.ndarray:
        cfg = self.cfg
        mins = rng.lognormal(math.log(cfg.retail_dwell_median_min), cfg.retail_dwell_sigma, count)
        mins = np.where(is_weekend, mins * cfg.weekend_dwell_multiplier, mins)
        return np.clip(mins, *cfg.retail_dwell_bounds_min) * 60.0

    def _compute_schedule(self, rng, X, Y, dwell, min_dep, active, home_xy):
        cfg = self.cfg
        n = X.shape[0]
        sec_per_hour = 3600.0

        order = np.argsort(~active, axis=1, kind="stable")
        x_ord = np.take_along_axis(X, order, 1)
        y_ord = np.take_along_axis(Y, order, 1)
        dwell_ord = np.take_along_axis(dwell, order, 1)
        min_dep_ord = np.take_along_axis(min_dep, order, 1)

        active_counts = active.sum(axis=1)
        is_pad = np.arange(NUM_SLOTS)[None, :] >= active_counts[:, None]
        x_ord = np.where(is_pad, home_xy[:, 0:1], x_ord)
        y_ord = np.where(is_pad, home_xy[:, 1:2], y_ord)
        dwell_ord = np.where(is_pad, 0.0, dwell_ord)
        min_dep_ord = np.where(is_pad, 0.0, min_dep_ord)

        leg_dist = np.abs(np.diff(x_ord, axis=1)) + np.abs(np.diff(y_ord, axis=1))
        prev_slot, next_slot = order[:, :-1], order[:, 1:]
        is_transit_leg = (
            ((prev_slot == Slot.HUB_HOME_OUT) & (next_slot == Slot.HUB_WORK_OUT))
            | ((prev_slot == Slot.HUB_WORK_BACK) & (next_slot == Slot.HUB_HOME_BACK))
        )

        walk_spd = rng.uniform(cfg.walk_speed_kmh[0], cfg.walk_speed_kmh[1], leg_dist.shape)
        veh_spd = np.clip(
            rng.lognormal(math.log(cfg.vehicle_speed_median_kmh), cfg.vehicle_speed_sigma, leg_dist.shape),
            *cfg.vehicle_speed_bounds_kmh,
        )
        transit_spd = rng.uniform(cfg.transit_speed_kmh[0], cfg.transit_speed_kmh[1], leg_dist.shape)
        speed = np.where(is_transit_leg, transit_spd, np.where(leg_dist < cfg.walk_threshold_km, walk_spd, veh_spd))

        travel_sec = np.zeros((n, NUM_SLOTS))
        travel_sec[:, 1:] = leg_dist / speed * sec_per_hour

        arrivals = np.empty((n, NUM_SLOTS))
        departures = np.empty((n, NUM_SLOTS))
        arrivals[:, 0] = -1.0
        departures[:, 0] = np.maximum(arrivals[:, 0] + dwell_ord[:, 0], min_dep_ord[:, 0])
        for i in range(1, NUM_SLOTS):
            arrivals[:, i] = departures[:, i - 1] + travel_sec[:, i]
            departures[:, i] = np.maximum(arrivals[:, i] + dwell_ord[:, i], min_dep_ord[:, i])

        return x_ord, y_ord, arrivals, departures, active_counts

    def _run_simulation(self, rng, pop: DevicePopulation) -> pd.DataFrame:
        cfg, grid, proj = self.cfg, self.grid, self.projector
        sec_per_hour = 3600.0
        n_devices = len(pop.ids)
        n_days = cfg.num_days
        n_rows = n_devices * n_days

        dev_idx = np.repeat(np.arange(n_devices), n_days)
        day_idx = np.tile(np.arange(n_days), n_devices)
        weekend = self.is_weekend[day_idx]
        dow_clamped = np.minimum(self.day_of_week[day_idx], 4)

        works_today = (~weekend) & pop.workday_mask[dev_idx, dow_clamped]
        commutes = works_today & (rng.random(n_rows) >= cfg.weekday_absence_prob)
        uses_transit = commutes & pop.uses_transit[dev_idx]

        visit_rate = pop.weekly_visits[dev_idx]
        prob_r1 = np.where(
            weekend,
            visit_rate * cfg.weekend_retail_share / 2.0,
            visit_rate * cfg.weekday_retail_share / 5.0,
        )
        does_r1 = rng.random(n_rows) < np.clip(prob_r1, 0.0, 0.95)
        prob_r2 = np.where(weekend, cfg.second_retail_prob_weekend, cfg.second_retail_prob_weekday)
        does_r2 = does_r1 & (rng.random(n_rows) < prob_r2)

        leave_commute = np.clip(rng.normal(pop.leave_mean_h[dev_idx], cfg.weekday_leave_daily_sd_h), 5.5, 10.5) * sec_per_hour
        leave_errand = rng.uniform(cfg.weekday_errand_window_h[0], cfg.weekday_errand_window_h[1], n_rows) * sec_per_hour
        leave_weekend = np.clip(
            rng.normal(cfg.weekend_leave_mean_h, cfg.weekend_leave_sd_h, n_rows),
            cfg.weekend_leave_bounds_h[0],
            cfg.weekend_leave_bounds_h[1],
        ) * sec_per_hour
        first_departure = np.where(commutes, leave_commute, np.where(weekend, leave_weekend, leave_errand))

        X = np.zeros((n_rows, NUM_SLOTS))
        Y = np.zeros((n_rows, NUM_SLOTS))
        dwell = np.zeros((n_rows, NUM_SLOTS))
        min_dep = np.zeros((n_rows, NUM_SLOTS))
        active = np.zeros((n_rows, NUM_SLOTS), dtype=bool)

        home_xy = pop.home_xy[dev_idx]
        work_xy = pop.work_xy[dev_idx]
        hub_home_xy = grid.hubs[pop.home_hub_idx[dev_idx]]
        hub_work_xy = grid.hubs[pop.work_hub_idx[dev_idx]]
        retail_anchor = np.where(commutes[:, None], work_xy, home_xy)

        def assign_slot(slot: Slot, coords: np.ndarray, is_active: np.ndarray | bool, dwell_sec):
            X[:, slot] = coords[:, 0]
            Y[:, slot] = coords[:, 1]
            active[:, slot] = is_active
            dwell[:, slot] = np.where(is_active, dwell_sec, 0.0)

        def jitter(sd: float) -> np.ndarray:
            return rng.normal(0.0, sd, (n_rows, 2))

        assign_slot(Slot.HOME_START, home_xy, True, 0.0)
        min_dep[:, Slot.HOME_START] = first_departure
        assign_slot(Slot.HUB_HOME_OUT, hub_home_xy + jitter(cfg.hub_spread_km), uses_transit, rng.uniform(3, 9, n_rows) * 60)
        assign_slot(Slot.HUB_WORK_OUT, hub_work_xy + jitter(cfg.hub_spread_km), uses_transit, rng.uniform(1, 4, n_rows) * 60)
        assign_slot(
            Slot.WORK,
            work_xy + jitter(0.02),
            commutes,
            np.clip(rng.normal(pop.work_dwell_mean_h[dev_idx], cfg.work_dwell_daily_sd_h), 4.0, 10.0) * sec_per_hour,
        )
        assign_slot(
            Slot.RETAIL_1,
            self._select_retail_destination(rng, pop, dev_idx, retail_anchor),
            does_r1,
            self._sample_retail_dwell_sec(rng, n_rows, weekend),
        )
        assign_slot(
            Slot.RETAIL_2,
            self._select_retail_destination(rng, pop, dev_idx, retail_anchor),
            does_r2,
            self._sample_retail_dwell_sec(rng, n_rows, weekend),
        )
        assign_slot(Slot.HUB_WORK_BACK, hub_work_xy + jitter(cfg.hub_spread_km), uses_transit, rng.uniform(2, 6, n_rows) * 60)
        assign_slot(Slot.HUB_HOME_BACK, hub_home_xy + jitter(cfg.hub_spread_km), uses_transit, rng.uniform(2, 6, n_rows) * 60)
        assign_slot(Slot.HOME_END, home_xy, True, np.full(n_rows, INF_DWELL))

        x_ord, y_ord, arrivals, departures, active_counts = self._compute_schedule(
            rng, X, Y, dwell, min_dep, active, home_xy
        )
        too_late = arrivals[np.arange(n_rows), active_counts - 1] > cfg.itinerary_end_by_hour * sec_per_hour
        if too_late.any():
            active[too_late, Slot.RETAIL_1] = False
            active[too_late, Slot.RETAIL_2] = False
            x_ord, y_ord, arrivals, departures, active_counts = self._compute_schedule(
                rng, X, Y, dwell, min_dep, active, home_xy
            )

        knots = np.stack([arrivals, departures], axis=2).reshape(n_rows, 2 * NUM_SLOTS)
        horiz_first = rng.random((n_rows, NUM_SLOTS)) < 0.5

        interval = float(cfg.ping_interval_seconds)
        win_start = cfg.active_start_hour * sec_per_hour
        win_end = cfg.active_end_hour * sec_per_hour
        n_pings = int((win_end - win_start) // interval) + 1

        ping_times = (
            win_start
            + rng.uniform(0.0, interval, (n_rows, 1))
            + np.arange(n_pings)[None, :] * interval
            + rng.uniform(-cfg.ping_jitter_fraction * interval, cfg.ping_jitter_fraction * interval, (n_rows, n_pings))
        )
        in_bounds = (ping_times >= win_start) & (ping_times < win_end)
        knot_idx = (knots[:, None, :] <= ping_times[:, :, None]).sum(axis=2)
        is_moving = ((knot_idx - 1) & 1) == 1
        hour_bin = np.clip((ping_times // sec_per_hour).astype(np.int64), 0, 23)

        emit_prob = (
            pop.ping_keep_prob[dev_idx][:, None]
            * self.hourly_profile[hour_bin]
            * np.where(is_moving, cfg.moving_ping_boost, 1.0)
        )
        keep_mask = in_bounds & (rng.random((n_rows, n_pings)) < np.minimum(emit_prob, cfg.max_ping_keep_prob))

        rows, cols = np.nonzero(keep_mask)
        t_kept = ping_times[rows, cols]
        k = knot_idx[rows, cols] - 1
        leg = k >> 1
        travelling = (k & 1) == 1
        next_leg = np.minimum(leg + 1, NUM_SLOTS - 1)

        x0, y0 = x_ord[rows, leg], y_ord[rows, leg]
        x1, y1 = x_ord[rows, next_leg], y_ord[rows, next_leg]
        t_dep, t_arr = departures[rows, leg], arrivals[rows, next_leg]

        frac = np.where(travelling, np.clip((t_kept - t_dep) / np.maximum(t_arr - t_dep, 1e-6), 0.0, 1.0), 0.0)
        dx, dy = x1 - x0, y1 - y0
        abs_x, abs_y = np.abs(dx), np.abs(dy)
        dist_along = frac * (abs_x + abs_y)
        hf = horiz_first[rows, leg]

        move_x = np.where(hf, np.minimum(dist_along, abs_x), np.maximum(dist_along - abs_y, 0.0))
        move_y = np.where(hf, np.maximum(dist_along - abs_x, 0.0), np.minimum(dist_along, abs_y))
        px = x0 + np.sign(dx) * move_x
        py = y0 + np.sign(dy) * move_y

        n_kept = len(t_kept)
        noise_km = np.where(
            rng.random(n_kept) < cfg.gps_outlier_prob,
            cfg.gps_outlier_sigma_m,
            cfg.gps_noise_sigma_m,
        ) / 1000.0
        px = np.clip(px + rng.standard_normal(n_kept) * noise_km, 0.0, proj.width_km)
        py = np.clip(py + rng.standard_normal(n_kept) * noise_km, 0.0, proj.height_km)

        lat, lon = proj.xy_to_latlon(px, py)
        decimals = cfg.coordinate_decimals
        lat = np.clip(np.round(lat, decimals), cfg.lat_min, cfg.lat_max)
        lon = np.clip(np.round(lon, decimals), cfg.lon_min, cfg.lon_max)
        timestamps = self.date_labels[day_idx[rows]] + self.time_labels[np.floor(t_kept).astype(np.int64)]

        return pd.DataFrame({
            "DeviceID": pop.ids[dev_idx[rows]],
            "Latitude": lat,
            "Longitude": lon,
            "Timestamp": timestamps,
        })


def _make_portable_path(conf: dict) -> dict:
    path_obj = Path(conf["output_path"])
    try:
        conf["output_path"] = str(path_obj.resolve().relative_to(Path(__file__).resolve().parent))
    except ValueError:
        conf["output_path"] = str(path_obj)
    return conf


def run_generation(cfg: Config, quiet: bool = False) -> dict:
    cfg.validate()
    log = (lambda *a, **k: None) if quiet else (lambda *a, **k: print(*a, **k, flush=True))
    start_time = time.time()

    if cfg.geography_is_placeholder:
        log("!" * 78)
        log("WARNING: city bounds and Store A/B coordinates are ILLUSTRATIVE PLACEHOLDERS.")
        log("         Edit config.py and set geography_is_placeholder = False for real use.")
        log("!" * 78)

    if cfg.num_devices is None and not (SUPPORTED_RECORD_RANGE[0] <= cfg.target_records <= SUPPORTED_RECORD_RANGE[1]):
        log(
            f"NOTE: target_records={cfg.target_records:,} is outside the supported range "
            f"{SUPPORTED_RECORD_RANGE[0]:,}-{SUPPORTED_RECORD_RANGE[1]:,}; generating anyway."
        )

    projector = GeoProjector(cfg)
    grid = construct_urban_grid(cfg, projector, np.random.default_rng(np.random.SeedSequence([cfg.seed, 0])))
    engine = TrajectoryEngine(cfg, projector, grid)

    out_path = Path(cfg.output_path)
    if out_path.suffix.lower() != ".parquet":
        out_path = out_path.with_suffix(".parquet")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = out_path.with_name(out_path.name + ".part")

    chunk_devices = max(1, cfg.chunk_device_days // cfg.num_days)
    record_goal = None if cfg.num_devices is not None else cfg.target_records

    total_written = devices_written = devices_created = rows_created = chunk_num = 0
    goal_label = f"{cfg.num_devices} devices" if record_goal is None else f"{record_goal:,} records"
    log(f"Generating {goal_label} over {cfg.num_days} days (seed={cfg.seed}) -> {out_path}")

    with pq.ParquetWriter(part_path, OUTPUT_SCHEMA, compression="snappy") as writer:
        while True:
            if record_goal is None:
                if devices_created >= cfg.num_devices:
                    break
                batch_devices = min(chunk_devices, cfg.num_devices - devices_created)
            else:
                remaining = record_goal - total_written
                if remaining <= 0:
                    break
                batch_devices = chunk_devices
                if rows_created:
                    rows_per_device = rows_created / devices_created
                    batch_devices = int(min(chunk_devices, max(1, math.ceil(remaining / rows_per_device * 1.03) + 1)))

            chunk_df = engine.simulate_chunk(chunk_num, devices_created, batch_devices)
            devices_created += batch_devices
            rows_created += len(chunk_df)

            if record_goal is not None and total_written + len(chunk_df) > record_goal:
                chunk_df = chunk_df.iloc[: record_goal - total_written]

            if len(chunk_df):
                devices_written += chunk_df["DeviceID"].nunique()
                arrow_table = pa.Table.from_pandas(chunk_df, schema=OUTPUT_SCHEMA, preserve_index=False)
                writer.write_table(arrow_table)

            total_written += len(chunk_df)
            chunk_num += 1
            pct_str = f"  ({100 * total_written / record_goal:5.1f}%)" if record_goal else ""
            log(f"  chunk {chunk_num:>4}: devices={devices_written:>8,}  records={total_written:>12,}{pct_str}")

    os.replace(part_path, out_path)

    elapsed = time.time() - start_time
    conf_payload = asdict(cfg)
    conf_payload["output_path"] = str(out_path)
    manifest = {
        "generator_version": GENERATOR_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "format": "parquet",
        "records_written": total_written,
        "devices_written": devices_written,
        "chunks": chunk_num,
        "elapsed_seconds": round(elapsed, 2),
        "config": _make_portable_path(conf_payload),
    }
    manifest_path = out_path.with_name(out_path.stem + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, default=str))

    log(f"Done: {total_written:,} records, {devices_written:,} devices in {elapsed:.1f}s")
    log(f"  data     : {out_path}\n  manifest : {manifest_path}")
    return manifest


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate synthetic GPS mobility data for GeoPulse.")
    parser.add_argument("--records", type=int, help="target number of records (default: config.py)")
    parser.add_argument("--devices", type=int, help="fix the device count instead of the record count")
    parser.add_argument("--days", type=int, help="number of simulated days")
    parser.add_argument("--start-date", type=date.fromisoformat, help="first day, YYYY-MM-DD")
    parser.add_argument("--seed", type=int, help="random seed")
    parser.add_argument("--ping-interval-min", type=float, help="nominal ping interval in minutes")
    parser.add_argument("--output", type=Path, help="output Parquet path")
    parser.add_argument("--quiet", action="store_true", help="suppress progress output")
    return parser


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    overrides = {}
    if args.records is not None:
        overrides["target_records"] = args.records
    if args.devices is not None:
        overrides["num_devices"] = args.devices
    if args.days is not None:
        overrides["num_days"] = args.days
    if args.start_date is not None:
        overrides["start_date"] = args.start_date
    if args.seed is not None:
        overrides["seed"] = args.seed
    if args.ping_interval_min is not None:
        overrides["ping_interval_seconds"] = int(round(args.ping_interval_min * 60))
    if args.output is not None:
        overrides["output_path"] = args.output

    cfg = replace(Config(), **overrides)
    try:
        run_generation(cfg, quiet=args.quiet)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())