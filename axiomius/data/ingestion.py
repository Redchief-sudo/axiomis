"""Load market CSV from one immutable byte snapshot, including its SHA256 fingerprint."""
import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


@dataclass(frozen=True)
class Bar:
    timestamp: str
    price: Decimal
    volume: Decimal


def load_bars_snapshot(filename: str | Path) -> tuple[list[Bar], str]:
    try:
        source = Path(filename).read_bytes()
        digest = hashlib.sha256(source).hexdigest()
        decoded = source.decode('utf-8-sig')
    except (OSError, UnicodeError) as exc:
        raise ValueError(f'Cannot read market input: {exc}') from exc
    bars = []
    try:
        reader = csv.DictReader(io.StringIO(decoded))
        if not {'timestamp', 'price', 'volume'}.issubset(reader.fieldnames or ()):
            raise ValueError('CSV requires timestamp,price,volume columns')
        previous = None
        for line, row in enumerate(reader, start=2):
            try:
                ts = datetime.fromisoformat(row['timestamp'].replace('Z', '+00:00'))
                if ts.tzinfo is None or ts.utcoffset() is None:
                    raise ValueError('timestamp must have UTC offset')
                ts = ts.astimezone(timezone.utc)
                price, volume = Decimal(row['price']), Decimal(row['volume'])
                if not (price.is_finite() and volume.is_finite() and price > 0 and volume >= 0):
                    raise ValueError('nonfinite or invalid market values')
                if previous is not None and ts <= previous:
                    raise ValueError('timestamps must strictly increase')
                previous = ts
                bars.append(Bar(ts.isoformat(), price, volume))
            except (ValueError, InvalidOperation, TypeError, AttributeError) as exc:
                raise ValueError(f'Invalid CSV row {line}: {exc}') from exc
    except csv.Error as exc:
        raise ValueError(f'Invalid CSV format: {exc}') from exc
    if len(bars) < 2:
        raise ValueError('At least 2 chronologically ordered observations required')
    return bars, digest


def load_bars(filename: str | Path) -> list[Bar]:
    return load_bars_snapshot(filename)[0]
