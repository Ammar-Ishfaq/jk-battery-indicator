"""Decides when to warn. Each warning fires once, then re-arms after recovery."""

LIMITS = {"low_percent": 20, "critical_percent": 10, "hot_c": 55, "cell_gap_v": 0.15}


class Alerts:
    def __init__(self, limits=None):
        self.limits = {**LIMITS, **(limits or {})}
        self.active = set()

    def check(self, d):
        """Return [(title, text)] for warnings that just started."""
        low, critical, hot_c, gap = (self.limits[k] for k in LIMITS)
        hot = max(d["temps"].values(), default=0)
        rules = [  # key, starts when, clears when, title, text
            ("critical", d["soc"] <= critical, d["soc"] > critical + 3,
             "Battery critical", f"{d['soc']}% left. Charge it now."),
            ("low", d["soc"] <= low, d["soc"] > low + 3,
             "Battery low", f"{d['soc']}% left."),
            ("hot", hot >= hot_c, hot < hot_c - 5,
             "Battery hot", f"{hot:.0f} °C"),
            ("gap", d["delta"] >= gap, d["delta"] < gap * 0.8,
             "Battery cells out of balance", f"Cell gap is {d['delta']:.3f} V."),
            ("alarm", d["alarms"] != 0, d["alarms"] == 0,
             "BMS alarm", f"Alarm code 0x{d['alarms']:04X}. See the JK app for details."),
        ]
        new = []
        for key, start, clear, title, text in rules:
            if start and key not in self.active:
                self.active.add(key)
                if not (key == "low" and "critical" in self.active):
                    new.append((title, text))
            elif clear:
                self.active.discard(key)
        return new
