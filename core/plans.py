"""Shared research-to-monitor schema. No broker access or file writes."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .quant import LabConfig, Pattern
from .strategies import PriceStrategy

SIGNAL_FIELDS = frozenset(LabConfig.model_fields) - {
    "market",
    "rules",
    "required",
    "start",
    "end",
    "first_entry",
    "last_entry",
    "expiry",
    "slip",
    "halt",
    "stop_pct",
    "target_pct",
    "coverage",
}


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)
    market: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    rules: list[PriceStrategy | Pattern] = Field(min_length=1, max_length=3)
    required: int = Field(ge=1, le=3)
    size: float = Field(gt=0)
    stop_pct: float = Field(gt=0, lt=100)
    target_pct: float | None = Field(default=None, gt=0, lt=100)
    first_entry: str = "09:20"
    last_entry: str = "15:10"
    parameters: dict[str, int | float] = Field(default_factory=dict)
    expiry: Literal["nearest", "next"] = "nearest"
    skip_zero_dte: bool = False
    strike_offset: int = Field(default=0, ge=-4, le=4)
    max_premium: float | None = Field(default=None, gt=0)
    max_spread_pct: float | None = Field(default=None, gt=0, lt=100)
    paper_only: bool = False

    @model_validator(mode="after")
    def check_parameters(self):
        if self.parameters.keys() - SIGNAL_FIELDS:
            raise ValueError("Unknown or non-signal parameter.")
        if self.market == "NIFTY":
            if not self.size.is_integer():
                raise ValueError("NIFTY plans require whole lots.")
        elif (
            self.expiry != "nearest" or self.skip_zero_dte or self.strike_offset or self.max_premium
        ):
            raise ValueError("Option selection applies only to NIFTY.")
        # Signal validation uses a session template, independent of broker symbol suffixes.
        LabConfig(
            rules=self.rules,
            required=self.required,
            first_entry=self.first_entry,
            last_entry=self.last_entry,
            **self.parameters,
        )
        return self


class PlanExport(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    config: LabConfig
    selected: str
    size: float = Field(gt=0)
    max_spread_pct: float | None = Field(default=None, gt=0, lt=100)

    def paper_plan(self):
        cfg = self.config
        if not cfg.stop_pct:
            raise ValueError("Set a stop loss and rerun the backtest before exporting.")
        if cfg.expiry != "nearest" or cfg.halt:
            raise ValueError(
                "Export supports nearest expiry and no research drawdown halt. Rerun with those settings."
            )
        if self.selected == "combined" and len(cfg.rules) > 1:
            rules, required = cfg.rules, cfg.required
        elif self.selected in cfg.rules:
            rules, required = [self.selected], 1
        else:
            raise ValueError("Unknown selected result.")
        return Plan(
            market=cfg.market,
            rules=rules,
            required=required,
            size=self.size,
            stop_pct=cfg.stop_pct,
            target_pct=cfg.target_pct,
            first_entry=cfg.first_entry,
            last_entry=cfg.last_entry,
            parameters=cfg.model_dump(include=SIGNAL_FIELDS),
            max_spread_pct=self.max_spread_pct,
            paper_only=True,
        )
