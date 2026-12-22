import io
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs

from core import nifty_data as nfo
from core.engine import Settings, simulate
from core.nifty import Frame, Premium, charges, fill_price

DAY = "2026-12-18"
EXP = date(2026, 12, 22)


def config(**overrides):
    return Settings(
        **dict(
            dict(
                market="NIFTY",
                symbol="NIFTY",
                start=DAY,
                end=DAY,
                expiry=EXP,
                interval="1m",
                strike=25650,
                lots=1,
                lot_size=65,
                source="csv",
                strategy="ema",
                fast=2,
                slow=3,
                fee=0,
                cost_model="bps",
                allocation=100,
                slip=0,
            ),
            **overrides,
        )
    )


def prices(spot=(25600, 25610, 25620, 25700, 25550, 25500, 25490), day=DAY):
    base = datetime.fromisoformat(day + "T09:15")
    rows = []
    for i, x in enumerate(spot):
        # Deliberately use premium moves that disagree with the underlying.
        legs = {}
        for k in (25500, 25550, 25600, 25650, 25700):
            legs[k, "CE"] = Premium(130 - i * 5, 128 - i * 5)
            legs[k, "PE"] = Premium(90 + i * 2, 91 + i * 2)
        rows.append(Frame((base + timedelta(minutes=i)).isoformat(), x, legs, EXP, 65))
    return rows


class NiftyTests(unittest.TestCase):
    def test_technical_candles_preserve_open_and_missing_values(self):
        rows = nfo.sample(config(source="sample", interval="5m"))
        self.assertEqual(simulate(config(interval="5m"), rows)["curve"][0][4:8],
                         [25660, rows[0].high, rows[0].low, rows[0].close])
        self.assertEqual(nfo.parse_csv(nfo.export(rows)), rows)
        self.assertEqual(simulate(config(), prices())["curve"][0][4:7], [None, None, None])

    def test_index_driven_switch_and_premium_accounting(self):
        r = simulate(config(), prices())
        self.assertEqual(
            [(e["side"], e["right"], e["price"]) for e in r["events"]],
            [("Buy", "CE", 115), ("Sell", "CE", 105), ("Buy", "PE", 100), ("Sell", "PE", 103)],
        )
        self.assertEqual(r["trades"][0]["pnl"], -10 * 65)
        self.assertEqual(r["trades"][1]["pnl"], 3 * 65)
        self.assertEqual(r["stats"]["pnl"], -7 * 65)
        self.assertIsNone(r["position"])

    def test_atm_locked_at_signal_not_fill(self):
        r = simulate(config(selection="atm"), prices())
        self.assertEqual([t["strike"] for t in r["trades"]], [25600, 25550])
        self.assertEqual(r["events"][0]["t"], DAY + "T09:18:00")
        self.assertEqual(r["events"][0]["qty"], 65)

    def test_lots_are_all_or_none(self):
        r = simulate(config(lots=3, direction="CE"), prices())
        self.assertEqual(r["trades"][0]["qty"], 195)
        self.assertEqual(len(r["trades"]), 1)
        self.assertEqual(simulate(config(direction="PE"), prices())["trades"][0]["right"], "PE")
        poor = simulate(config(lots=2, capital=1000), prices())
        self.assertFalse(poor["trades"])
        self.assertTrue(all(x["side"] == "Skip" for x in poor["events"]))

    def test_exit_cutoff_cancels_reversal(self):
        r = simulate(config(square_off="09:20"), prices())
        self.assertEqual(len(r["trades"]), 1)
        self.assertEqual(r["trades"][0]["exit"], DAY + "T09:20:00")
        self.assertEqual(r["trades"][0]["reason"], "Intraday cutoff")
        self.assertFalse(simulate(config(square_off="09:18"), prices())["trades"])

    def test_no_trade_on_constant_index(self):
        self.assertFalse(simulate(config(), prices([25650] * 8))["events"])

    def test_wrong_interval_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "spacing"):
            nfo.history(config(interval="5m"), prices())

    def test_stop_uses_premium(self):
        r = simulate(config(stop=1), prices())
        self.assertEqual(r["trades"][0]["reason"], "Premium stop")
        self.assertEqual(r["trades"][0]["sell"], 110)

    def test_ask_bid_and_costs(self):
        rows = prices()
        for r in rows:
            r.legs[25650, "CE"] = Premium.quote(100, 101)
        cfg = config(cost_model="zerodha", slip=1, direction="CE")
        trade = simulate(cfg, rows)["trades"][0]
        self.assertEqual(trade["buy"], 101.05)
        self.assertEqual(trade["sell"], 99.95)
        self.assertGreater(charges(cfg, 10000, False), charges(cfg, 10000, True))
        self.assertAlmostEqual(trade["pnl"], (99.95 - 101.05) * 65 - trade["fee"])
        self.assertEqual(fill_price(110.25, True, 0, 0.05), 110.25)

    def test_reject_missing_and_wrong_contract(self):
        with self.assertRaises(ValueError):
            config(end="2026-12-23")
        with self.assertRaises(ValueError):
            config(strategy="book")
        with self.assertRaises(ValueError):
            config(source="kite", selection="atm")
        with self.assertRaises(ValueError):
            config(square_off="15:31")
        with self.assertRaisesRegex(ValueError, "lot size"):
            simulate(config(lot_size=75), prices())
        rows = prices()
        del rows[3].legs[25650, "CE"]
        with self.assertRaisesRegex(ValueError, "Missing"):
            simulate(config(), rows)

    def test_csv_roundtrip_and_zones(self):
        rows = prices()
        text = nfo.export(rows).replace("T09:15:00", "T03:45:00Z")
        self.assertEqual(nfo.parse_csv(text), rows)
        invalid = text.splitlines()
        del invalid[1]
        with self.assertRaises(ValueError):
            nfo.parse_csv("\n".join(invalid))
        with self.assertRaises(ValueError):
            nfo.parse_csv("timestamp,close\n2026-12-18,200")

    def test_new_session_resets_warmup_and_closes_last_bar(self):
        cfg = config(end="2026-12-21")
        rows, name = nfo.history(cfg, prices() + prices(day="2026-12-21"))
        result = simulate(cfg, rows)
        self.assertEqual(len(result["trades"]), 4)
        self.assertTrue(all(t["entry"][:10] == t["exit"][:10] for t in result["trades"]))
        self.assertIsNone(result["curve"][7][8])
        self.assertEqual(result["trades"][2]["entry"], "2026-12-21T09:18:00")

    @patch("core.nifty_data.urlopen")
    def test_master_filters_non_nifty_and_incomplete(self, reader):
        csv = (
            "tradingsymbol,name,expiry,strike,tick_size,lot_size,instrument_type,segment,exchange\n"
        )
        for sym in ("NIFTY", "BANKNIFTY"):
            for side in ("CE", "PE"):
                csv += f"{sym}26D2225650{side},{sym},2026-12-22,25650,0.05,65,{side},NFO-OPT,NFO\n"
        csv += "UNPAIRED,NIFTY,2026-12-22,25700,0.05,65,CE,NFO-OPT,NFO\n"
        reader.return_value = io.BytesIO(csv.encode())
        nfo.kite_contracts.cache_clear()
        pairs = nfo.kite_contracts(date.fromisoformat(DAY))
        nfo.kite_contracts.cache_clear()
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["pe"], "NIFTY26D2225650PE")

    @patch("core.nifty_data.sleep")
    @patch("core.nifty_data.kite_pair", return_value=dict(ce="C", pe="P"))
    @patch("core.nifty_data.kite_get")
    def test_kite_combines_only_matching_times(self, get, pair, sleep):
        def responses(path):
            if path.startswith("quote?"):
                names = parse_qs(path.split("?")[1])["i"]
                self.assertEqual(names, ["NSE:NIFTY 50", "NFO:C", "NFO:P"])
                return {key: dict(instrument_token=i + 1) for i, key in enumerate(names)}
            p = [0, 25000, 101, 104][int(path.split("/")[2])]
            return {"candles": [["2025-05-12T09:15:00+0530", p, p, p, p, 0]]}

        get.side_effect = responses
        cfg = config(source="kite", start="2025-05-12", end="2025-05-12")
        row = nfo.kite_history(cfg)[0]
        self.assertEqual(row.close, 25000)
        self.assertEqual(row.legs[25650, "PE"].opening, 104)


if __name__ == "__main__":
    unittest.main()
