"""Download historical quotes from Alpaca into the CSV format the backtester reads.

    python -m market_maker.download_quotes --symbols AAPL MSFT SPY \\
        --start 2026-12-01T14:30:00Z --end 2026-12-01T16:00:00Z --out data/quotes.csv

Credentials come from config.json or MARKET_MAKER_API_KEY / MARKET_MAKER_API_SECRET,
the same as the live bot. The free IEX feed is the default; pass --feed sip if your
Alpaca plan includes it. Quote data is dense (liquid symbols can produce
hundreds of thousands of quotes an hour), so start with a short window.
Include SPY to give the strategy's market-bias signal something to follow.
"""

import argparse
import csv
from datetime import datetime
from typing import Iterable, List

from market_maker.config_manager import ConfigManager

CSV_FIELDS = ["timestamp", "symbol", "bid", "ask", "bid_size", "ask_size"]


def _parse_time(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text)


def quotes_to_rows(quotes: Iterable) -> List[dict]:
    """Convert alpaca-py Quote objects to CSV rows, sorted by time."""
    rows = []
    for q in quotes:
        rows.append({
            "timestamp": q.timestamp.isoformat(),
            "symbol": q.symbol,
            "bid": q.bid_price,
            "ask": q.ask_price,
            "bid_size": int(q.bid_size or 0),
            "ask_size": int(q.ask_size or 0),
        })
    rows.sort(key=lambda r: r["timestamp"])
    return rows


def write_rows(rows: List[dict], path: str) -> None:
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def fetch_quotes(api_config: dict, symbols: List[str], start: datetime, end: datetime,
                 feed: str = "iex", limit=None, client=None) -> List:
    from alpaca.data.enums import DataFeed
    from alpaca.data.requests import StockQuotesRequest

    if client is None:
        from alpaca.data.historical import StockHistoricalDataClient
        client = StockHistoricalDataClient(api_key=api_config["key"], secret_key=api_config["secret"])
    request = StockQuotesRequest(symbol_or_symbols=symbols, start=start, end=end,
                                 feed=DataFeed(feed), limit=limit)
    quote_set = client.get_stock_quotes(request)  # alpaca-py follows pagination for us
    data = quote_set.data if hasattr(quote_set, "data") else quote_set
    return [q for symbol in symbols for q in data.get(symbol, [])]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Download Alpaca historical quotes for backtesting.")
    parser.add_argument("--symbols", nargs="+", required=True)
    parser.add_argument("--start", required=True, help="ISO 8601 start, e.g. 2026-12-01T14:30:00Z")
    parser.add_argument("--end", required=True, help="ISO 8601 end")
    parser.add_argument("--out", required=True, help="CSV file to write")
    parser.add_argument("--feed", default="iex", choices=["iex", "sip"])
    parser.add_argument("--limit", type=int, help="max quotes to fetch in total")
    parser.add_argument("--config", default="config.json")
    args = parser.parse_args(argv)

    api_config = ConfigManager(config_file=args.config).get_api_config()
    quotes = fetch_quotes(api_config, args.symbols, _parse_time(args.start), _parse_time(args.end),
                          feed=args.feed, limit=args.limit)
    rows = quotes_to_rows(quotes)
    write_rows(rows, args.out)
    print(f"Wrote {len(rows):,} quotes for {', '.join(args.symbols)} to {args.out}")


if __name__ == "__main__":
    main()
