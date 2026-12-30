"""Read-only per-segment display selection. No writes to either forecast table."""
from datetime import datetime, timezone
from functools import lru_cache

UTC = timezone.utc


def latest_window(rows, window, cutoff):
    """Newest measured endpoint with enough causal history, newest row wins per slot.

    Rows arrive newest first. A measured slot can seed at most two missing slots.
    Do not join separate data sources, or bridge a larger gap.
    """
    values = {}
    previous = end = oldest = None
    found = False
    for at, speed in rows:
        if at > cutoff:
            continue
        tick = int(at.timestamp() // 300)
        if tick == previous:
            continue
        previous = tick
        if found and tick < end - 12:
            break
        if speed is None or not 0 <= speed <= 180:
            continue
        if not found and (oldest is None or oldest - tick > 3):
            values.clear()
            end = tick
        values[tick] = (at, speed)
        oldest = tick
        if end - tick >= window - 1:
            found = True
            if end - tick >= 12:
                break
    return tuple(reversed(values.values())) if found else ()


class Display:
    def __init__(self, driver):
        self.driver = driver
        self.predict = lru_cache(maxsize=256)(self._predict)

    def _predict(self, rid, name, direction, records):
        road = self.driver.road_by_id[rid]
        if (road['name'], road['direction']) != (name, direction):
            return None
        rows = [{'queried_at': t.isoformat(), 'speed_kmh': v} for t, v in records]
        result, _ = self.driver.compute(road, records[-1][0], rows)
        return result

    def select(self, road, meta, now):
        # Always read SQLite first; cache only the frozen model output, keyed by
        # exact input values and timestamps, never the decision to fall back.
        with self.driver.connect() as conn:
            cursor = conn.execute("""SELECT queried_at,speed_kmh FROM observations
                WHERE road_id=? AND queried_at<=?
                ORDER BY queried_at DESC,snapshot_id DESC,source_row DESC""",
                (road['road_id'], now.isoformat(timespec='microseconds')))
            records = latest_window(((datetime.fromisoformat(t), v) for t, v in cursor),
                                    meta['window'], now)
        if not records:
            return None
        prediction = self.predict(road['road_id'], road['name'], road['direction'], records)
        if not prediction:
            return None
        return 'sqlite', records, prediction

