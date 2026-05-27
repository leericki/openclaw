"""
Capital Securities (群益) live quote feed — SKCOM COM API.

Root cause of OnConnection 3003 never firing: COM events require a Windows
GUI message pump.  Fix: run tkinter mainloop on the main thread so Win32
messages are dispatched; init_api() is scheduled via root.after() so it
executes inside the loop.

Flow: Login → ConnectByID → EnterMonitor (all in init_api)
      OnConnection nKind=3003 → subscribe quote ticks
      OnNotifyQuote           → write to market_data.db / live_quotes
"""

import os
import sqlite3
import tkinter as tk
from datetime import datetime
from pathlib import Path

import comtypes.client
from dotenv import load_dotenv

load_dotenv()

CAPITAL_ID: str = os.environ["CAPITAL_ID"]
CAPITAL_PWD: str = os.environ["CAPITAL_PWD"]

# Adjust if your installation is in a different directory
SKCOM_PATH: str = r"C:\Program Files (x86)\Capital\Capital Futures Quotation\SKCOM.dll"

DB_PATH = Path(__file__).parent / "market_data.db"

# Stocks to subscribe after login (add/remove as needed)
WATCH_STOCKS: list[str] = ["2330", "2317", "0050"]

# Module-level COM objects — set inside init_api()
_root: tk.Tk | None = None
_center = None
_quote = None


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def _init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS live_quotes (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                stock_id  TEXT    NOT NULL,
                price     REAL,
                volume    INTEGER,
                ts        TEXT    NOT NULL
            )
        """)


def _write_quote(stock_id: str, price: float, volume: int) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO live_quotes (stock_id, price, volume, ts) VALUES (?,?,?,?)",
            (stock_id, price, volume, datetime.now().isoformat()),
        )


# ---------------------------------------------------------------------------
# COM event sinks
# ---------------------------------------------------------------------------

class _CenterEvents:
    def OnConnection(self, nKind: int, nCode: int) -> None:  # noqa: N802
        print(f"[Center] OnConnection  nKind={nKind}  nCode={nCode}")
        if nKind == 3003:
            print("[Center] ✓ Login OK — subscribing quote ticks")
            assert _root is not None
            _root.after(0, _subscribe_stocks)

    def OnTimer(self) -> None:  # noqa: N802
        pass


class _QuoteEvents:
    def OnConnection(self, nKind: int, nCode: int) -> None:  # noqa: N802
        print(f"[Quote]  OnConnection  nKind={nKind}  nCode={nCode}")

    def OnNotifyQuote(self, sMarketNo: int, nStockidx: int) -> None:  # noqa: N802
        try:
            assert _quote is not None
            bi = _quote.SKQuoteLib_GetStockByIndex(sMarketNo, nStockidx)
            stock_id: str = bi.bstrStockNo.strip()
            price: float = bi.nClose / 100.0
            volume: int = bi.nTQVol
            _write_quote(stock_id, price, volume)
            print(f"[Quote]  {stock_id}  price={price:.2f}  vol={volume}")
        except Exception as exc:  # noqa: BLE001
            print(f"[Quote]  OnNotifyQuote error: {exc}")

    def OnNotifyServerTime(  # noqa: N802
        self, sMarketNo: int, nHour: int, nMinute: int, nSecond: int
    ) -> None:
        pass


# ---------------------------------------------------------------------------
# Post-login actions (scheduled on root.after so they run in the message pump)
# ---------------------------------------------------------------------------

def _subscribe_stocks() -> None:
    assert _quote is not None
    for sym in WATCH_STOCKS:
        nCode = _quote.SKQuoteLib_RequestTicks(-1, sym)
        print(f"[Quote]  Subscribe {sym}  nCode={nCode}")


# ---------------------------------------------------------------------------
# COM initialisation — runs inside tkinter mainloop via root.after(500, ...)
# ---------------------------------------------------------------------------

def init_api() -> None:
    """Load SKCOM, create COM objects, register event sinks, then Login →
    ConnectByID → EnterMonitor.  Must be called from inside the tkinter
    mainloop so that the Win32 message pump is already running."""
    global _center, _quote

    print(f"[Init]  Loading SKCOM from {SKCOM_PATH} …")
    comtypes.client.GetModule(SKCOM_PATH)

    # comtypes.client.GetModule() generates comtypes/gen/SKCOMLib.py on first run
    import comtypes.gen.SKCOMLib as sk  # noqa: PLC0415

    _center = comtypes.client.CreateObject(sk.SKCenter, interface=sk.ISKCenter)
    _quote = comtypes.client.CreateObject(sk.SKQuote, interface=sk.ISKQuote)

    # Register event sinks before any calls that might fire events
    comtypes.client.GetEvents(_center, _CenterEvents())
    comtypes.client.GetEvents(_quote, _QuoteEvents())

    nCode = _center.SKCenterLib_Login(CAPITAL_ID, CAPITAL_PWD)
    print(f"[Init]  Login        nCode={nCode}")

    nCode = _center.SKCenterLib_ConnectByID(CAPITAL_ID)
    print(f"[Init]  ConnectByID  nCode={nCode}")

    nCode = _quote.SKQuoteLib_EnterMonitor()
    print(f"[Init]  EnterMonitor nCode={nCode}")

    print("[Init]  Waiting for OnConnection nKind=3003 …")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    global _root

    _init_db()

    # Tkinter mainloop runs on the main thread and drives the Win32 message
    # pump — this is what delivers COM connection/quote events to our sinks.
    _root = tk.Tk()
    _root.withdraw()  # no visible window; message pump still runs

    # Schedule COM init after mainloop is running (500 ms grace period)
    _root.after(500, init_api)

    print("[Main]  tkinter mainloop started — COM message pump active")
    _root.mainloop()


if __name__ == "__main__":
    main()
